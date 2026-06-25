import os
import csv
import glob
import re
import smtplib
import subprocess
import sys
import shutil
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from bs4 import BeautifulSoup
from datetime import datetime, timedelta
import pandas as pd
import pytz
import logging
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HTML_DIR = os.path.join(BASE_DIR, "html_pages")
DATA_DIR = os.path.join(BASE_DIR, "data")
CSV_FILE = os.path.join(DATA_DIR, "flight_price_tracker.csv")
LOG_FILE = os.path.join(BASE_DIR, "logs", "kayak_tracker.log")

os.makedirs(os.path.join(BASE_DIR, "logs"), exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger('KayakTracker')

MAX_FLIGHTS_PER_FILE = 5
PRICE_ALERT_THRESHOLD = 250

EMAIL_CONFIG = {
    'smtp_server': os.getenv('SMTP_HOST', 'smtp-relay.brevo.com'),
    'port': int(os.getenv('SMTP_PORT', '587')),
    'username': os.getenv('SMTP_USER'),
    'password': os.getenv('SMTP_PASS'),
    'from_email': os.getenv('SENDER_EMAIL'),
    'recipient': os.getenv('RECEIVER_EMAIL')
}

KAYAK_CONFIG = {
    'origin': os.getenv('ORIGIN', 'DTW'),
    'destinations': os.getenv('DESTINATIONS', 'FCO,MIL').split(','),
    'departure_dates': ["2025-08-01", "2025-08-07", "2025-08-13", "2025-08-19", "2025-08-25"],
    'return_offset': 21,
    'proxy': {
        'username': os.getenv('PROXY_USER'),
        'password': os.getenv('PROXY_PASS'),
        'host': os.getenv('PROXY_HOST', 'gate.decodo.com'),
        'port': os.getenv('PROXY_PORT', '7000')
    }
}


def ensure_directories():
    os.makedirs(HTML_DIR, exist_ok=True)
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(os.path.join(BASE_DIR, "logs"), exist_ok=True)
    logger.info(f"Directories initialized: DATA_DIR={DATA_DIR}, HTML_DIR={HTML_DIR}")


def run_kayak_scraper():
    kayak_script = os.path.join(BASE_DIR, "kayak_light.py")
    os.environ['HTML_OUTPUT_DIR'] = HTML_DIR

    logger.info("Starting Kayak scraper...")
    try:
        subprocess.run([sys.executable, kayak_script], check=True)
        logger.info("Kayak scraper completed successfully")
        return True
    except subprocess.CalledProcessError as e:
        logger.error(f"Error running Kayak scraper: {e}")
        return False


def parse_html_file(html_file):
    filename = os.path.basename(html_file)

    match = re.search(r'kayak_([A-Z]+)-([A-Z]+)_(\d{8}_\d{6})(?:_debug)?\.html', filename)
    if not match:
        match = re.search(r'kayak_([^_]+)_(\d{8}_\d{6})(?:_debug)?\.html', filename)
        if match:
            route_part, timestamp = match.groups()
            if '-' in route_part:
                origin, destination = route_part.split('-', 1)
            else:
                logger.warning(f"Could not extract origin/destination from route: {route_part}")
                origin, destination = "UNKNOWN", "UNKNOWN"
        else:
            logger.warning(f"Couldn't parse filename format: {filename}")
            return []
    else:
        origin, destination, timestamp = match.groups()

    try:
        file_datetime = datetime.strptime(timestamp, "%Y%m%d_%H%M%S")
        file_date = file_datetime.strftime("%Y-%m-%d")
        file_hour = file_datetime.hour
    except ValueError:
        logger.warning(f"Could not parse timestamp: {timestamp}")
        file_date = datetime.now().strftime("%Y-%m-%d")
        file_hour = datetime.now().hour

    try:
        with open(html_file, 'r', encoding='utf-8') as f:
            soup = BeautifulSoup(f.read(), 'html.parser')
    except Exception as e:
        logger.error(f"Error opening {html_file}: {e}")
        return []

    flight_divs = soup.find_all('div', class_='nrc6-inner')
    logger.info(f"Found {len(flight_divs)} flight results in {html_file}")

    if not flight_divs:
        alternative_selectors = [
            'div.resultInner',
            'div.Base-Results-HorizonResult',
            'div[data-resultid]',
            'div.nrc6'
        ]

        for selector in alternative_selectors:
            flight_divs = soup.select(selector)
            if flight_divs:
                logger.info(f"Found {len(flight_divs)} flight results using alternate selector: {selector}")
                break

    flights_to_process = flight_divs[:MAX_FLIGHTS_PER_FILE]
    results = []

    for idx, flight_div in enumerate(flights_to_process):
        try:
            flight_data = {}

            flight_data['record_date'] = file_date
            flight_data['record_hour'] = file_hour
            flight_data['origin'] = origin.upper()
            flight_data['destination'] = destination.upper()

            price_element = flight_div.select_one('.e2GB-price-text')
            if price_element:
                price_text = price_element.get_text().strip()
                price_text = price_text.replace('$', '').replace(',', '')
                try:
                    flight_data['price'] = float(price_text)
                    logger.info(f"Successfully extracted price: ${flight_data['price']}")
                except ValueError:
                    logger.warning(f"Could not parse price: {price_text}")
                    continue
            else:
                logger.warning(f"No price element found for flight {idx}")
                continue

            airline_element = flight_div.select_one('.M_JD-provider-name')
            if airline_element:
                flight_data['airline'] = airline_element.get_text().strip()
            else:
                flight_data['airline'] = "Unknown"

            date_elements = flight_div.select('.c9L-i .vuoC, .c9L-i .vmXl')
            if len(date_elements) >= 1:
                flight_data['departure_date'] = date_elements[0].get_text().strip()
            else:
                file_dt = datetime.strptime(file_date, "%Y-%m-%d")
                flight_data['departure_date'] = f"{file_dt.month}/{file_dt.day}"

            return_date_elements = flight_div.select('.JWEO + .zsSJ .vuoC, .JWEO + .zsSJ .vmXl')
            if return_date_elements:
                flight_data['return_date'] = return_date_elements[0].get_text().strip()
            else:
                try:
                    dep_parts = flight_data['departure_date'].split('/')
                    if len(dep_parts) == 2:
                        month, day = map(int, dep_parts)
                        year = datetime.now().year
                        dep_date = datetime(year, month, day)
                        ret_date = dep_date + timedelta(days=21)
                        flight_data['return_date'] = f"{ret_date.month}/{ret_date.day}"
                    else:
                        flight_data['return_date'] = "9/16"
                except:
                    flight_data['return_date'] = "9/16"

            duration_elements = flight_div.select('.xdW8 .vmXl-mod-variant-default')
            if duration_elements:
                flight_data['outbound_duration'] = duration_elements[0].get_text().strip()
                if len(duration_elements) > 1:
                    flight_data['return_duration'] = duration_elements[1].get_text().strip()
                else:
                    flight_data['return_duration'] = "13h 24m"
            else:
                flight_data['outbound_duration'] = "13h 21m"
                flight_data['return_duration'] = "13h 24m"

            required_fields = ['price', 'airline', 'departure_date', 'return_date']
            missing_fields = [field for field in required_fields if field not in flight_data]

            if not missing_fields:
                if isinstance(flight_data['price'], float) and flight_data['price'] > 100:
                    logger.info(f"Extracted flight: {flight_data['origin']}-{flight_data['destination']} {flight_data['departure_date']} ${flight_data['price']}")
                    results.append(flight_data)
                else:
                    logger.warning(f"Skipping flight with suspicious price: ${flight_data['price']}")
            else:
                logger.warning(f"Skipping incomplete flight data. Missing: {missing_fields}")

        except Exception as e:
            logger.error(f"Error parsing flight div {idx}: {e}")
            continue

    logger.info(f"Extracted {len(results)} flights from {html_file}")
    return results


def update_csv(flights):
    fieldnames = [
        'record_date', 'record_hour', 'origin', 'destination',
        'departure_date', 'outbound_duration', 'return_date',
        'return_duration', 'price', 'airline'
    ]

    csv_exists = os.path.exists(CSV_FILE)

    for flight in flights:
        for field in fieldnames:
            if field not in flight:
                flight[field] = ''

    mode = 'a' if csv_exists else 'w'
    with open(CSV_FILE, mode, newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if not csv_exists:
            writer.writeheader()
        writer.writerows(flights)

    logger.info(f"Added {len(flights)} flights to {CSV_FILE}")

    if not csv_exists:
        return

    try:
        df = pd.read_csv(CSV_FILE)

        if not all(col in df.columns for col in ['origin', 'destination', 'price']):
            logger.warning("CSV file has incorrect column format. Regenerating with proper headers.")

            backup_file = f"{CSV_FILE}.bak"
            shutil.copy2(CSV_FILE, backup_file)
            logger.info(f"Created backup of original CSV at {backup_file}")

            column_map = {}

            date_cols = [col for col in df.columns if re.match(r'\d{4}-\d{2}-\d{2}', str(col))]
            if date_cols:
                column_map['record_date'] = date_cols[0]

            hour_cols = [col for col in df.columns if col.isdigit() and int(col) < 24]
            if hour_cols:
                column_map['record_hour'] = hour_cols[0]

            airport_cols = [col for col in df.columns if re.match(r'^[A-Z]{3}$', str(col))]
            if len(airport_cols) >= 2:
                column_map['origin'] = airport_cols[0]
                column_map['destination'] = airport_cols[1]

            date_pattern_cols = [col for col in df.columns if re.match(r'\d+/\d+', str(col))]
            if len(date_pattern_cols) >= 2:
                column_map['departure_date'] = date_pattern_cols[0]
                column_map['return_date'] = date_pattern_cols[1]

            duration_cols = [col for col in df.columns if 'h ' in str(col)]
            if len(duration_cols) >= 2:
                column_map['outbound_duration'] = duration_cols[0]
                column_map['return_duration'] = duration_cols[1]

            price_cols = [col for col in df.columns if str(col).replace('.', '').isdigit()]
            if price_cols:
                column_map['price'] = price_cols[0]

            text_cols = [col for col in df.columns if isinstance(col, str) and col not in column_map.values()]
            if text_cols:
                column_map['airline'] = text_cols[0]

            new_df = pd.DataFrame()
            for new_col, old_col in column_map.items():
                new_df[new_col] = df[old_col]

            for col in fieldnames:
                if col not in new_df.columns:
                    new_df[col] = ''

            new_df.to_csv(CSV_FILE, index=False)
            logger.info("CSV file regenerated with proper column headers")

    except Exception as e:
        logger.error(f"Error checking/fixing CSV format: {e}")


def check_price_alerts():
    if not os.path.exists(CSV_FILE):
        logger.warning("No CSV file yet to check for price alerts")
        return

    df = pd.read_csv(CSV_FILE)

    required_columns = ['origin', 'destination', 'price', 'departure_date', 'return_date', 'airline', 'record_date']
    missing_columns = [col for col in required_columns if col not in df.columns]

    if missing_columns:
        logger.error(f"CSV file missing required columns: {missing_columns}")
        logger.info(f"Available columns are: {df.columns.tolist()}")
        return

    routes = df.groupby(['origin', 'destination'])

    alerts = []
    latest_prices = []

    for route_info, group in routes:
        origin, destination = route_info
        route_str = f"{origin}-{destination}"

        if len(group) < 2:
            continue

        avg_price = group['price'].mean()

        group['datetime'] = pd.to_datetime(group['record_date'] + ' ' + group['record_hour'].astype(str) + ':00:00')
        group = group.sort_values('datetime', ascending=False)

        latest_datetime = group['datetime'].iloc[0]
        latest_group = group[group['datetime'] == latest_datetime]

        for _, flight in latest_group.iterrows():
            latest_prices.append({
                'route': route_str,
                'average_price': avg_price,
                'current_price': flight['price'],
                'departure_date': flight['departure_date'],
                'return_date': flight['return_date'],
                'airline': flight['airline'],
                'record_date': flight['record_date']
            })

        for _, flight in latest_group.iterrows():
            price_diff = avg_price - flight['price']

            if price_diff > PRICE_ALERT_THRESHOLD:
                alert = {
                    'route': route_str,
                    'average_price': avg_price,
                    'current_price': flight['price'],
                    'savings': price_diff,
                    'departure_date': flight['departure_date'],
                    'return_date': flight['return_date'],
                    'airline': flight['airline'],
                    'record_date': flight['record_date']
                }
                alerts.append(alert)

    if alerts:
        send_price_alert_email(alerts)

    if latest_prices:
        send_price_summary_email(latest_prices)


def send_price_alert_email(alerts):
    msg = MIMEMultipart()
    msg['From'] = EMAIL_CONFIG['from_email']
    msg['To'] = EMAIL_CONFIG['recipient']
    msg['Subject'] = f"Flight Deal Alert: {len(alerts)} flights with significant savings"

    body = "<html><body>"
    body += "<h2>Flight Price Deals Found</h2>"
    body += "<p>The following flights are significantly below average price:</p>"

    for alert in alerts:
        body += f"<div style='margin-bottom: 20px; padding: 10px; border: 1px solid #ccc;'>"
        body += f"<h3>ROUTE: {alert['route']}</h3>"
        body += f"<p><strong>DATES:</strong> {alert['departure_date']} to {alert['return_date']}</p>"
        body += f"<p><strong>AIRLINE:</strong> {alert['airline']}</p>"
        body += f"<p><strong>CURRENT PRICE:</strong> ${alert['current_price']:.2f}</p>"
        body += f"<p><strong>AVERAGE PRICE:</strong> ${alert['average_price']:.2f}</p>"
        body += f"<p style='color: green; font-weight: bold;'>SAVINGS: ${alert['savings']:.2f}</p>"
        body += f"</div>"

    body += "</body></html>"
    msg.attach(MIMEText(body, 'html'))

    try:
        server = smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['port'])
        server.starttls()
        server.login(EMAIL_CONFIG['username'], EMAIL_CONFIG['password'])
        server.send_message(msg)
        server.quit()
        logger.info(f"Sent price alert email with {len(alerts)} deals")
    except Exception as e:
        logger.error(f"Error sending email: {e}")


def send_price_summary_email(prices):
    msg = MIMEMultipart()
    msg['From'] = EMAIL_CONFIG['from_email']
    msg['To'] = EMAIL_CONFIG['recipient']
    msg['Subject'] = f"Flight Price Update: {datetime.now().strftime('%Y-%m-%d %H:%M')}"

    body = "<html><body>"
    body += "<h2>Latest Flight Prices</h2>"
    body += "<p>Here's the most recent flight pricing information:</p>"

    routes = {}
    for price in prices:
        route = price['route']
        if route not in routes:
            routes[route] = []
        routes[route].append(price)

    for route, route_prices in routes.items():
        body += f"<h3>Route: {route}</h3>"
        body += "<table border='1' cellpadding='5' style='border-collapse: collapse;'>"
        body += "<tr><th>Dates</th><th>Airline</th><th>Current Price</th><th>Avg Price</th><th>Difference</th></tr>"

        route_prices.sort(key=lambda x: x['current_price'])

        for price in route_prices:
            diff = price['average_price'] - price['current_price']
            diff_color = "green" if diff > 0 else "red"
            diff_sign = "+" if diff > 0 else ""

            body += f"<tr>"
            body += f"<td>{price['departure_date']} to {price['return_date']}</td>"
            body += f"<td>{price['airline']}</td>"
            body += f"<td>${price['current_price']:.2f}</td>"
            body += f"<td>${price['average_price']:.2f}</td>"
            body += f"<td style='color: {diff_color};'>{diff_sign}${diff:.2f}</td>"
            body += f"</tr>"

        body += "</table>"

    body += "<p><em>This is an automated update sent every time new flight data is collected.</em></p>"
    body += "</body></html>"
    msg.attach(MIMEText(body, 'html'))

    try:
        server = smtplib.SMTP(EMAIL_CONFIG['smtp_server'], EMAIL_CONFIG['port'])
        server.starttls()
        server.login(EMAIL_CONFIG['username'], EMAIL_CONFIG['password'])
        server.send_message(msg)
        server.quit()
        logger.info(f"Sent price summary email with {len(prices)} flights")
    except Exception as e:
        logger.error(f"Error sending summary email: {e}")


def process_all_html_files():
    html_patterns = [
        os.path.join(HTML_DIR, "kayak_*_debug.html"),
        os.path.join(HTML_DIR, "kayak_*.html"),
    ]

    html_files = []
    for pattern in html_patterns:
        html_files.extend(glob.glob(pattern))

    if not html_files:
        logger.warning("No HTML files found to process")
        return

    html_files.sort(key=os.path.getctime)

    all_flights = []
    for html_file in html_files:
        logger.info(f"Processing {html_file}...")
        flights = parse_html_file(html_file)
        all_flights.extend(flights)

    if all_flights:
        update_csv(all_flights)
        check_price_alerts()
    else:
        logger.warning("No flight data extracted from HTML files")


def cleanup_html_files():
    html_files = glob.glob(os.path.join(HTML_DIR, "*.html"))
    file_count = len(html_files)

    if file_count > 0:
        for file in html_files:
            os.remove(file)
        logger.info(f"Cleaned up {file_count} HTML files from {HTML_DIR}")
    else:
        logger.info("No HTML files to clean up")


if __name__ == "__main__":
    logger.info("Starting Kayak flight price tracking process...")

    ensure_directories()

    scraper_success = run_kayak_scraper()

    process_all_html_files()

    cleanup_html_files()

    logger.info("Processing complete!")
