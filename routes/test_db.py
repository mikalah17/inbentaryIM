import mysql.connector
import configparser

config = configparser.ConfigParser()
config.read('config.ini')

try:
    db = mysql.connector.connect(
        host=config['database']['host'],
        user=config['database']['user'],
        password=config['database']['password'],
        database=config['database']['database']
    )
    print("✅ Success! Python can talk to the database.")
    db.close()
except Exception as e:
    print(f"❌ Connection failed: {e}")