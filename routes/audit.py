from flask import Blueprint, request, jsonify
import oracledb
import configparser
import os

audit_bp = Blueprint('audit', __name__)

config = configparser.ConfigParser()
config_path = os.path.join(os.path.dirname(__file__), '../config.ini')
config.read(config_path)

def get_db():
    return oracledb.connect(
        user=config['database']['user'],
        password=config['database']['password'],
        dsn=f"{config['database']['host']}:{config['database']['port']}/{config['database']['service_name']}"
    )

@audit_bp.route('/api/audit', methods=['GET'])
def get_audit_logs():
    try:
        db     = get_db()
        cursor = db.cursor()

        # NOTE: Oracle table is audit_logs (not 'audit'), column is timestamp_col (not 'timestamp')
        cursor.execute('''
            SELECT
                a.audit_id        AS id,
                u.username        AS usr,
                a.module_name     AS module,
                a.action_details  AS action,
                a.timestamp_col   AS ts
            FROM audit_logs a
            LEFT JOIN users u ON a.user_id = u.user_id
            ORDER BY a.audit_id DESC
        ''')
        rows = cursor.fetchall()

        # Map column positions: 0=id, 1=usr, 2=module, 3=action, 4=ts
        result = []
        for row in rows:
            ts = row[4]
            ts_str = ts.strftime('%a, %d %b %Y %H:%M:%S GMT') if hasattr(ts, 'strftime') else str(ts)

            # action_details is a CLOB in Oracle — read it if needed
            action = row[3]
            if hasattr(action, 'read'):
                action = action.read()

            result.append({
                'id':        row[0],
                'user':      row[1] if row[1] else 'SYSTEM',
                'module':    row[2] if row[2] else 'General',
                'action':    action if action else 'No details',
                'timestamp': ts_str,
            })

        cursor.close()
        db.close()
        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500