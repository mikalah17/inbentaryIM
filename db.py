import oracledb

def get_connection():
    connection = oracledb.connect(
        user="inbentary",
        password="password",
        dsn="localhost/XEPDB1"
    )
    return connection