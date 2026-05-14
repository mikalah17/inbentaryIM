import oracledb
import configparser

config = configparser.ConfigParser()
config.read('config.ini')

try:
    db = oracledb.connect(
        user=config['database']['user'],
        password=config['database']['password'],
        dsn=f"{config['database']['host']}:{config['database']['port']}/{config['database']['service_name']}"
    )
    print("✅ Success! Python can talk to the Oracle database.")
    db.close()
except Exception as e:
    print(f"❌ Connection failed: {e}")