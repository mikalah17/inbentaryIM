from flask import Blueprint, request, jsonify
import mysql.connector
import configparser

audit_bp = Blueprint('audit', __name__)

config = configparser.ConfigParser()
config.read('config.ini')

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
    """
    Returns all audit logs, newest first, with the username joined.

    Optional query params:
      - q: search string (matches username, module_name, action_details)

    Response:
    [
      {
        "id":         1,
        "user":       "Rio",
        "module":     "User Authentication",
        "action":     "User \"Rio\" logged in successfully.",
        "timestamp":  "Wed, 29 Apr 2026 23:58:00 GMT"
      },
      ...
    ]
    """
    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute('''
            SELECT
                a.audit_id       AS id,
                u.username       AS user,
                a.module_name    AS module,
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
            ts     = row['timestamp']
            ts_str = ts.strftime('%a, %d %b %Y %H:%M:%S GMT') if hasattr(ts, 'strftime') else str(ts)
            result.append({
                'id':        row['id'],
                'user':      row['user'] or 'System',
                'module':    row['module'] or '',
                'action':    row['action'] or '',
                'timestamp': ts_str,
            })

        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500