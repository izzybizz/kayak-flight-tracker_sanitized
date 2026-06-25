#!/usr/bin/env python3
import os
import zipfile
import json
import time
from datetime import datetime, timedelta
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from webdriver_manager.chrome import ChromeDriverManager
from selenium.webdriver.common.action_chains import ActionChains
import random
import math
import pytz
import logging
from fake_useragent import UserAgent
from selenium_stealth import stealth
import numpy as np
from scipy import interpolate
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

LOG_DIR = os.path.join(BASE_DIR, "logs")
os.makedirs(LOG_DIR, exist_ok=True)
LOG_FILE = os.path.join(LOG_DIR, "kayak_scraper.log")

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('KayakScraper')

HTML_OUTPUT_DIR = os.getenv('HTML_OUTPUT_DIR', os.path.join(BASE_DIR, "html_pages"))

if not os.path.exists(HTML_OUTPUT_DIR):
    os.makedirs(HTML_OUTPUT_DIR)
    logger.info(f"Created HTML output directory: {HTML_OUTPUT_DIR}")


class KayakAPIScraper:
    def __init__(self, proxy_config=None):
        self.proxy_config = proxy_config
        self.api_endpoints = [
            '/apiservices/flightsearch/graphql',
            '/apiservices/pricing/v2.0/flights',
            '/api/flights',
            '/k/flight/listings',
            '/flights/results',
            '/search/flight'
        ]
        self.captured_responses = []
        self.ua = UserAgent()

        self.accept_languages = [
            'en-US,en;q=0.9',
            'en-US,en;q=0.8,es;q=0.5',
            'en-GB,en;q=0.9,en-US;q=0.8',
            'en-CA,en;q=0.9,fr-CA;q=0.7',
            'en,de;q=0.9,fr;q=0.8'
        ]

        self.sec_ch_ua_platforms = [
            '"Windows"', '"macOS"', '"Linux"', '"Android"', '"iOS"'
        ]

        self.sec_ch_ua_mobile = ['"?0"', '"?1"']

        self.browser_fingerprints = [
            {
                "platform": "Win32",
                "userAgent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
                "viewport": {"width": 1920, "height": 1080},
                "screen": {"width": 1920, "height": 1080, "colorDepth": 24},
                "timezone": -240,
                "language": "en-US",
                "languages": ["en-US", "en"],
                "hardwareConcurrency": 8,
                "deviceMemory": 8,
                "webgl_vendor": "Google Inc. (Intel)",
                "webgl_renderer": "ANGLE (Intel, Intel(R) UHD Graphics Direct3D11 vs_5_0 ps_5_0)"
            },
            {
                "platform": "MacIntel",
                "userAgent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
                "viewport": {"width": 1440, "height": 900},
                "screen": {"width": 1440, "height": 900, "colorDepth": 30},
                "timezone": -420,
                "language": "en-US",
                "languages": ["en-US", "en", "es"],
                "hardwareConcurrency": 10,
                "deviceMemory": 8,
                "webgl_vendor": "Google Inc. (Apple)",
                "webgl_renderer": "ANGLE (Apple, Apple M1 Pro, OpenGL 4.1)"
            },
            {
                "platform": "Linux x86_64",
                "userAgent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
                "viewport": {"width": 1280, "height": 1024},
                "screen": {"width": 1280, "height": 1024, "colorDepth": 24},
                "timezone": -240,
                "language": "en-US",
                "languages": ["en-US", "en"],
                "hardwareConcurrency": 4,
                "deviceMemory": 4,
                "webgl_vendor": "Google Inc. (Mesa)",
                "webgl_renderer": "ANGLE (Mesa, Mesa DRI Intel(R) HD Graphics)"
            }
        ]

    def configure_browser(self):
        chrome_options = Options()

        chrome_options.add_argument('--headless=new')
        chrome_options.add_argument('--no-sandbox')
        chrome_options.add_argument('--disable-dev-shm-usage')

        user_agent = self.ua.random
        chrome_options.add_argument(f'--user-agent={user_agent}')

        chrome_options.add_argument('--disable-gpu')
        chrome_options.add_argument('--disable-blink-features=AutomationControlled')
        chrome_options.add_experimental_option('excludeSwitches', ['enable-automation'])
        chrome_options.add_experimental_option('useAutomationExtension', False)

        fingerprint = random.choice(self.browser_fingerprints)

        chrome_options.add_argument(f'--window-size={fingerprint["viewport"]["width"]},{fingerprint["viewport"]["height"]}')

        chrome_options.set_capability('goog:loggingPrefs', {'performance': 'ALL'})

        if self.proxy_config:
            proxy = self.format_proxy_url()
            chrome_options.add_argument(f'--proxy-server={proxy}')
            logger.info(f"Using proxy: {self.proxy_config['host']}:{self.proxy_config['port']}")

        return chrome_options, fingerprint

    def format_proxy_url(self):
        if not self.proxy_config:
            return None

        proxy = f"http://{self.proxy_config['username']}:{self.proxy_config['password']}@{self.proxy_config['host']}:{self.proxy_config['port']}"

        if "?" not in proxy:
            rotation_id = random.randint(10000, 99999)
            proxy = f"{proxy}?session={rotation_id}"

        return proxy

    def intercept_flight_api(self, driver):
        driver.execute_cdp_cmd('Network.enable', {})

        def process_browser_logs():
            try:
                logs = driver.get_log('performance')
                for entry in logs:
                    try:
                        log = json.loads(entry['message'])['message']
                        if log['method'] == 'Network.responseReceived':
                            request_id = log['params']['requestId']
                            request_url = log['params']['response']['url']

                            if any(api in request_url for api in self.api_endpoints):
                                try:
                                    response = driver.execute_cdp_cmd('Network.getResponseBody', {'requestId': request_id})
                                    self.captured_responses.append(json.loads(response['body']))
                                except Exception as e:
                                    logger.debug(f"Could not decode response: {e}")
                    except Exception as e:
                        logger.debug(f"Error processing log entry: {e}")
            except Exception as e:
                logger.error(f"Error getting browser logs: {e}")

        driver.process_browser_logs = process_browser_logs

    def validate_proxy(self):
        if not self.proxy_config:
            return True

        chrome_options, _ = self.configure_browser()

        try:
            service = Service(ChromeDriverManager().install())
            driver = webdriver.Chrome(service=service, options=chrome_options)
            driver.set_page_load_timeout(30)

            logger.info(f"Testing proxy connection to {self.proxy_config['host']}:{self.proxy_config['port']}")
            driver.get("https://www.google.com")
            logger.info("Proxy test successful!")
            return True

        except Exception as e:
            logger.error(f"Proxy test failed: {e}")
            return False
        finally:
            if 'driver' in locals():
                driver.quit()

    def apply_stealth_techniques(self, driver, fingerprint):
        stealth(
            driver,
            user_agent=fingerprint["userAgent"],
            languages=fingerprint["languages"],
            vendor="Google Inc.",
            platform=fingerprint["platform"],
            webgl_vendor=fingerprint["webgl_vendor"],
            renderer=fingerprint["webgl_renderer"],
            fix_hairline=True,
            run_on_insecure_origins=True
        )

        driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
            "source": f"""
                Object.defineProperty(Intl.DateTimeFormat.prototype, 'resolvedOptions', {{
                    get: () => function() {{
                        return {{ timeZone: 'America/New_York', locale: '{fingerprint["language"]}' }};
                    }}
                }});

                Object.defineProperty(navigator, 'hardwareConcurrency', {{
                    get: () => {fingerprint["hardwareConcurrency"]}
                }});

                Object.defineProperty(navigator, 'deviceMemory', {{
                    get: () => {fingerprint["deviceMemory"]}
                }});

                Object.defineProperty(window.screen, 'width', {{ get: () => {fingerprint["screen"]["width"]} }});
                Object.defineProperty(window.screen, 'height', {{ get: () => {fingerprint["screen"]["height"]} }});
                Object.defineProperty(window.screen, 'colorDepth', {{ get: () => {fingerprint["screen"]["colorDepth"]} }});
                Object.defineProperty(window.screen, 'pixelDepth', {{ get: () => {fingerprint["screen"]["colorDepth"]} }});
            """
        })

    def natural_mouse_movement(self, driver, start_x=None, start_y=None, end_x=None, end_y=None, steps=None, duration=None):
        viewport_width = driver.execute_script("return window.innerWidth")
        viewport_height = driver.execute_script("return window.innerHeight")

        if start_x is None or start_y is None:
            start_x = random.randint(100, viewport_width - 100)
            start_y = random.randint(100, viewport_height - 100)

        if end_x is None or end_y is None:
            end_x = random.randint(100, viewport_width - 100)
            end_y = random.randint(100, viewport_height - 100)

        if steps is None:
            steps = random.randint(15, 35)

        if duration is None:
            distance = ((end_x - start_x)**2 + (end_y - start_y)**2)**0.5
            duration = 0.5 + (distance / 1000) * random.uniform(0.8, 1.5)

        num_control_points = random.randint(3, 4)
        control_x = np.array([start_x])
        control_y = np.array([start_y])

        for i in range(1, num_control_points):
            t = i / num_control_points
            randomness = 50 * math.sin(t * math.pi)
            next_x = start_x + t * (end_x - start_x) + random.uniform(-randomness, randomness)
            next_y = start_y + t * (end_y - start_y) + random.uniform(-randomness, randomness)
            control_x = np.append(control_x, next_x)
            control_y = np.append(control_y, next_y)

        control_x = np.append(control_x, end_x)
        control_y = np.append(control_y, end_y)

        x = np.linspace(0, 1, len(control_x))
        curve_x = interpolate.splrep(x, control_x, s=0)
        curve_y = interpolate.splrep(x, control_y, s=0)

        t_points = np.linspace(0, 1, steps)
        points_x = interpolate.splev(t_points, curve_x)
        points_y = interpolate.splev(t_points, curve_y)

        current_x, current_y = start_x, start_y
        for i in range(1, len(points_x)):
            move_x = points_x[i] - current_x
            move_y = points_y[i] - current_y

            actions = ActionChains(driver)
            actions.move_by_offset(move_x, move_y)
            actions.perform()

            current_x, current_y = points_x[i], points_y[i]
            time.sleep(duration / steps * random.uniform(0.9, 1.1))

        return current_x, current_y

    def perform_human_like_interaction(self, driver):
        logger.info("Performing human-like interactions with the page...")

        driver.execute_script("""
            document.addEventListener('mousemove', function(e) {
                document.querySelector('body').setAttribute('data-mouse-x', e.clientX);
                document.querySelector('body').setAttribute('data-mouse-y', e.clientY);
            });
        """)

        self.natural_mouse_movement(
            driver,
            random.randint(100, 300),
            random.randint(100, 200),
            random.randint(400, 700),
            random.randint(150, 250)
        )

        time.sleep(random.uniform(1.0, 2.5))

        scroll_height = driver.execute_script("return Math.max(document.body.scrollHeight, document.body.offsetHeight);")
        viewport_height = driver.execute_script("return window.innerHeight")
        max_scroll = min(scroll_height - viewport_height, 1500)

        num_scrolls = random.randint(3, 5)
        for i in range(num_scrolls):
            if i == 0:
                scroll_amount = random.randint(300, 500)
            else:
                scroll_amount = random.randint(200, 400)

                if random.random() > 0.85 and driver.execute_script("return window.pageYOffset") > 300:
                    scroll_amount = -random.randint(50, 150)

            increments = random.randint(5, 12)
            for j in range(increments):
                partial_scroll = scroll_amount * (j+1) / increments
                driver.execute_script(f"window.scrollTo(0, {partial_scroll});")
                time.sleep(random.uniform(0.03, 0.08))

            if random.random() > 0.3:
                viewport_width = driver.execute_script("return window.innerWidth")
                self.natural_mouse_movement(
                    driver,
                    None, None,
                    random.randint(100, viewport_width - 100),
                    random.randint(100, viewport_height - 100)
                )

            time.sleep(random.uniform(1.5, 3.5))

    def check_for_blocking(self, driver):
        page_source = driver.page_source.lower()

        route = driver.current_url.split('/flights/')[1].split('/')[0] if '/flights/' in driver.current_url else "unknown"
        date_str = datetime.now().strftime('%Y%m%d_%H%M%S')
        debug_file = os.path.join(HTML_OUTPUT_DIR, f"kayak_{route}_{date_str}_debug.html")
        with open(debug_file, 'w', encoding='utf-8') as f:
            f.write(driver.page_source)
        logger.info(f"Saved debug page source to {debug_file}")

        blocking_indicators = [
            {'text': 'captcha', 'context': ['verify', 'human', 'security']},
            {'text': 'unusual activity', 'context': []},
            {'text': 'suspicious activity', 'context': []},
            {'text': 'verify you are a human', 'context': []},
            {'text': 'too many requests', 'context': []},
            {'text': 'access denied', 'context': []},
            {'text': 'blocked', 'context': ['access', 'security', 'automated']},
            {'text': 'security check', 'context': []}
        ]

        for indicator in blocking_indicators:
            main_text = indicator['text']
            if main_text in page_source:
                if indicator['context']:
                    for context_term in indicator['context']:
                        main_pos = page_source.find(main_text)
                        context_pos = page_source.find(context_term)
                        if context_pos != -1 and abs(main_pos - context_pos) < 500:
                            logger.warning(f"Blocking detected: '{main_text}' found with context '{context_term}'")
                            return True
                else:
                    logger.warning(f"Blocking detected: '{main_text}' found in page source")
                    return True

        if len(page_source) < 5000:
            expected_elements = ['booking', 'flight', 'search', 'kayak', 'results']
            if not any(elem in page_source for elem in expected_elements):
                logger.warning(f"Suspiciously small page size ({len(page_source)} bytes) without expected elements")
                return True

        return False

    def scrape_flights(self, origin, dest, departure_date, return_date=None, flex_days=3):
        if dest.upper() == "ROM":
            logger.info("Correcting 'ROM' to 'FCO' (Rome Fiumicino Airport)")
            dest = "FCO"

        eastern = pytz.timezone('US/Eastern')
        current_time_et = datetime.now(eastern)
        timestamp = current_time_et.strftime('%Y%m%d_%H%M%S')
        route = f"{origin.upper()}-{dest.upper()}"
        departure_clean = departure_date.replace("-", "")

        if return_date:
            return_clean = return_date.replace("-", "")
            url = f"https://www.kayak.com/flights/{route}/{departure_date}-flexible-{flex_days}days/{return_date}-flexible-{flex_days}days?sort=price_a"
            filename_prefix = f"kayak_{route}_{departure_clean}_{return_clean}"
        else:
            url = f"https://www.kayak.com/flights/{route}/{departure_date}-flexible-{flex_days}days?sort=price_a"
            filename_prefix = f"kayak_{route}_{departure_clean}"

        logger.info(f"Loading URL: {url}")

        chrome_options, fingerprint = self.configure_browser()

        try:
            service = Service(ChromeDriverManager().install())
            driver = webdriver.Chrome(service=service, options=chrome_options)

            self.apply_stealth_techniques(driver, fingerprint)
            self.intercept_flight_api(driver)
            driver.set_page_load_timeout(90)

            try:
                logger.info(f"Loading page: {url}")
                driver.get(url)
                logger.info("Page loaded successfully")

                time.sleep(5 + random.uniform(1.0, 3.0))

                if self.check_for_blocking(driver):
                    logger.warning("Detected blocking/captcha page. Trying next approach...")
                    return None

            except Exception as e:
                logger.error(f"Error loading page: {e}")
                if "timeout" in str(e).lower():
                    logger.info("Page load timed out, but continuing...")
                else:
                    return None

            self.perform_human_like_interaction(driver)

            start_time = time.time()
            wait_time = 120
            logger.info(f"Waiting for flight data to load (max {wait_time} seconds)...")

            while time.time() - start_time < wait_time:
                driver.process_browser_logs()

                if self.has_valid_responses():
                    logger.info("Flight data successfully loaded via API")
                    break

                if "nrc6-inner" in driver.page_source:
                    logger.info("Flight data found in HTML")
                    break

                elapsed = time.time() - start_time
                if elapsed > 15 and (elapsed % random.randint(15, 25)) < 1:
                    logger.info("Performing additional natural interactions...")
                    driver.execute_script(f"window.scrollBy(0, {random.randint(200, 400)})")

                time.sleep(random.uniform(0.5, 1.5))

            driver.process_browser_logs()

            if self.captured_responses:
                api_filename = f"{filename_prefix}_{timestamp}_api.json"
                with open(api_filename, 'w', encoding='utf-8') as f:
                    json.dump(self.captured_responses, f, indent=2)
                logger.info(f"Saved API responses to {api_filename}")

                parsed_results = self.parse_api_responses()
                driver.quit()
                return parsed_results
            else:
                logger.warning("No API responses captured. Saving page source...")
                html_filename = os.path.join(HTML_OUTPUT_DIR, f"{filename_prefix}_{timestamp}.html")
                with open(html_filename, 'w', encoding='utf-8') as f:
                    f.write(driver.page_source)
                logger.info(f"Saved HTML to {html_filename}")

        finally:
            if 'driver' in locals():
                try:
                    driver.quit()
                    logger.info("Browser closed successfully")
                except Exception as e:
                    logger.error(f"Error closing browser: {e}")

        return None

    def has_valid_responses(self):
        if not self.captured_responses:
            return False

        for response in self.captured_responses:
            if isinstance(response, dict):
                if 'data' in response and 'flights' in response['data']:
                    return True
                if 'results' in response:
                    return True
            elif isinstance(response, list) and len(response) > 0:
                return True

        return False

    def parse_api_responses(self):
        results = []

        for response in self.captured_responses:
            try:
                if isinstance(response, dict):
                    if 'data' in response and 'flights' in response['data']:
                        results.extend(self.parse_graphql_response(response))
                    elif 'results' in response:
                        results.extend(self.parse_legacy_response(response))
                elif isinstance(response, list):
                    results.extend(response)
            except Exception as e:
                logger.error(f"Error parsing API response: {e}")
                continue

        return results

    def parse_graphql_response(self, response):
        flights = []

        try:
            for flight in response['data']['flights']:
                flight_data = {
                    'departure': flight.get('departure', {}),
                    'arrival': flight.get('arrival', {}),
                    'price': flight.get('price', {}),
                    'airline': flight.get('airline', {}),
                    'duration': flight.get('duration'),
                    'stops': flight.get('stops'),
                    'flightNumber': flight.get('flightNumber'),
                    'timestamp': datetime.now().isoformat()
                }
                flights.append(flight_data)
        except Exception as e:
            logger.error(f"Error parsing GraphQL response: {e}")

        return flights

    def parse_legacy_response(self, response):
        flights = []

        try:
            for result in response['results']:
                flight_data = {
                    'departure': {
                        'time': result.get('depart'),
                        'airport': result.get('orig')
                    },
                    'arrival': {
                        'time': result.get('ret'),
                        'airport': result.get('dest')
                    },
                    'price': {
                        'amount': result.get('price'),
                        'currency': result.get('currency')
                    },
                    'airline': result.get('airline'),
                    'duration': result.get('duration'),
                    'stops': result.get('stops'),
                    'flightNumber': result.get('flightNumber'),
                    'timestamp': datetime.now().isoformat()
                }
                flights.append(flight_data)
        except Exception as e:
            logger.error(f"Error parsing legacy response: {e}")

        return flights


if __name__ == "__main__":
    proxy_config = {
        'username': os.getenv('PROXY_USER'),
        'password': os.getenv('PROXY_PASS'),
        'host': os.getenv('PROXY_HOST', 'gate.decodo.com'),
        'port': os.getenv('PROXY_PORT', '7000')
    } if os.getenv('USE_PROXY', 'false').lower() == 'true' else None

    scraper = KayakAPIScraper(proxy_config=proxy_config)

    origin = os.getenv('ORIGIN', 'DTW')
    destinations = os.getenv('DESTINATIONS', 'STO,OSL,OTP,MIL,DUB,FCO,GVA,ZRH,BRU,BCN,MAD,LON,PAR,AMS,LIS,ATH').split(',')
    departure_dates = os.getenv('DEPARTURE_DATES', '2025-08-01,2025-08-07,2025-08-13,2025-08-19,2025-08-25').split(',')
    return_offset = int(os.getenv('RETURN_OFFSET', '21'))

    results = []

    for dest in destinations:
        logger.info(f"\nSearching flights to {dest}...")

        for departure_date in departure_dates:
            departure_obj = datetime.strptime(departure_date, "%Y-%m-%d")
            return_obj = departure_obj + timedelta(days=return_offset)
            return_date = return_obj.strftime("%Y-%m-%d")

            try:
                logger.info(f"\nSearching {origin} to {dest}: {departure_date} to {return_date} (±3 days)")
                result = scraper.scrape_flights(origin, dest, departure_date, return_date)
                results.append(result)
                logger.info(f"Search completed: {result}")

                delay = random.uniform(10, 20)
                logger.info(f"Waiting {delay:.1f} seconds before next search...")
                time.sleep(delay)

            except Exception as e:
                logger.error(f"Error during search: {e}")

    logger.info("\nAll searches completed!")
    logger.info(f"Successfully captured {len(results)} result sets")

    with open('final_results.json', 'w') as f:
        json.dump(results, f, indent=2)
    logger.info("Saved final results to final_results.json")
