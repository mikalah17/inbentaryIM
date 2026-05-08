from flask import Blueprint, request, jsonify
import mysql.connector
import configparser
import os

audit_bp = Blueprint('audit', __name__)

config = configparser.ConfigParser()
# Path safety to ensure config is read correctly
config_path = os.path.join(os.path.dirname(__file__), '../config.ini')
config.read(config_path)

def get_db():
    return mysql.connector.connect(
        host=config['database']['host'],
        port=int(config['database']['port']),
        user=config['database']['user'],
        password=config['database']['password'],
        database=config['database']['database']
    )

@audit_bp.route('/api/audit', methods=['GET'])
def get_audit_logs():
    try:
        db = get_db()
        cursor = db.cursor(dictionary=True)

        # Using ALIASES (AS) to keep the JSON keys clean
        cursor.execute('''
            SELECT
                a.audit_id      AS id,
                u.username      AS user,
                a.module_name   AS module,
                a.action_details AS action,
                a.timestamp
            FROM audit a
            LEFT JOIN users u ON a.user_id = u.user_id
            ORDER BY a.audit_id DESC
        ''')
        rows = cursor.fetchall()
        cursor.close()
        db.close()

        result = []
        for row in rows:
            ts = row['timestamp']
            # Standardizing timestamp format
            ts_str = ts.strftime('%a, %d %b %Y %H:%M:%S GMT') if hasattr(ts, 'strftime') else str(ts)
            
            result.append({
                'id':      row['id'],
                'user':    row['user'] if row['user'] else 'SYSTEM',
                'module':  row['module'] if row['module'] else 'General',
                'action':  row['action'] if row['action'] else 'No details',
                'timestamp': ts_str,
            })

        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500