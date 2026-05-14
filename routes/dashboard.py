from flask import Blueprint, jsonify, session
import oracledb
import configparser
from datetime import date

dashboard_bp = Blueprint('dashboard', __name__)

config = configparser.ConfigParser()
config.read('config.ini')

def get_db():
    return oracledb.connect(
        user=config['database']['user'],
        password=config['database']['password'],
        dsn=f"{config['database']['host']}:{config['database']['port']}/{config['database']['service_name']}"
    )


# ── LOW STOCK PRODUCTS ────────────────────────────────────────────────────────

@dashboard_bp.route('/api/dashboard/low-stock', methods=['GET'])
def get_low_stock():
    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute('''
            SELECT
                product_id          AS id,
                product_name        AS product,
                category,
                price,
                stock_quantity      AS stock,
                low_stock_threshold AS reorder_level
            FROM products
            WHERE stock_quantity <= low_stock_threshold
            ORDER BY stock_quantity ASC
        ''')
        columns = [col[0].lower() for col in cursor.description]
        rows    = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.close()
        db.close()

        for row in rows:
            row['price'] = float(row['price'])

        return jsonify(rows), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── TODAY'S TRANSACTIONS ──────────────────────────────────────────────────────

@dashboard_bp.route('/api/dashboard/todays-transactions', methods=['GET'])
def get_todays_transactions():
    try:
        db     = get_db()
        cursor = db.cursor()

        # Oracle: TRUNC(date) instead of DATE(ts), no CURDATE() — use TRUNC(SYSDATE)
        # column is transaction_date (not timestamp), total_amount (not total)
        cursor.execute('''
            SELECT
                t.transaction_id  AS id,
                u.username        AS usr,
                t.transaction_date,
                t.total_amount    AS total,
                t.status
            FROM transactions t
            LEFT JOIN users u ON t.user_id = u.user_id
            WHERE TRUNC(t.transaction_date) = TRUNC(SYSDATE)
            ORDER BY t.transaction_date DESC
        ''')
        # 0=id, 1=usr, 2=transaction_date, 3=total, 4=status
        rows = cursor.fetchall()
        cursor.close()
        db.close()

        result = []
        for row in rows:
            ts     = row[2]
            ts_str = ts.strftime('%a, %d %b %Y %H:%M:%S GMT') if hasattr(ts, 'strftime') else str(ts)
            result.append({
                'id':        row[0],
                'user':      row[1] or 'Unknown',
                'timestamp': ts_str,
                'total':     float(row[3]) if row[3] else 0.0,
                'status':    row[4],
            })

        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── TOP SALES BY CATEGORY ─────────────────────────────────────────────────────

@dashboard_bp.route('/api/dashboard/sales-by-category', methods=['GET'])
def get_sales_by_category():
    try:
        db     = get_db()
        cursor = db.cursor()

        # Oracle: table is transaction_details (not transactions_details)
        cursor.execute('''
            SELECT
                p.category,
                SUM(td.subtotal) AS total_sales
            FROM transaction_details td
            LEFT JOIN products p     ON td.product_id     = p.product_id
            LEFT JOIN transactions t ON td.transaction_id = t.transaction_id
            WHERE t.status != 'Voided'
            GROUP BY p.category
            ORDER BY total_sales DESC
        ''')
        rows = cursor.fetchall()
        cursor.close()
        db.close()

        grand_total = sum(float(r[1]) for r in rows) or 1

        result = []
        for row in rows:
            sales = float(row[1])
            result.append({
                'category':    row[0] or 'Uncategorized',
                'total_sales': round(sales, 2),
                'percentage':  round((sales / grand_total) * 100, 1),
            })

        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500