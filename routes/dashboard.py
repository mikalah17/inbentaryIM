from flask import Blueprint, jsonify, session
import mysql.connector
import configparser
from datetime import date

dashboard_bp = Blueprint('dashboard', __name__)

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


# ── LOW STOCK PRODUCTS ────────────────────────────────────────────────────────
# Returns products where stock_quantity <= low_stock_threshold

@dashboard_bp.route('/api/dashboard/low-stock', methods=['GET'])
def get_low_stock():
    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)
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
        rows = cursor.fetchall()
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
# Returns all transactions whose timestamp falls on today's date (server time)

@dashboard_bp.route('/api/dashboard/todays-transactions', methods=['GET'])
def get_todays_transactions():
    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute('''
            SELECT
                t.transaction_id  AS id,
                u.username        AS user,
                t.timestamp,
                t.total_amount    AS total,
                t.status
            FROM transactions t
            LEFT JOIN users u ON t.user_id = u.user_id
            WHERE DATE(t.timestamp) = CURDATE()
            ORDER BY t.timestamp DESC
        ''')
        txs = cursor.fetchall()
        cursor.close()
        db.close()

        result = []
        for tx in txs:
            ts     = tx['timestamp']
            ts_str = ts.strftime('%a, %d %b %Y %H:%M:%S GMT') if hasattr(ts, 'strftime') else str(ts)
            result.append({
                'id':        tx['id'],
                'user':      tx['user'] or 'Unknown',
                'timestamp': ts_str,
                'total':     float(tx['total']) if tx['total'] else 0.0,
                'status':    tx['status'],
            })

        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── TOP SALES BY CATEGORY ─────────────────────────────────────────────────────
# Returns total revenue per category from all non-voided transactions,
# sorted descending. Each entry includes a percentage of the grand total.

@dashboard_bp.route('/api/dashboard/sales-by-category', methods=['GET'])
def get_sales_by_category():
    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute('''
            SELECT
                p.category,
                SUM(td.subtotal) AS total_sales
            FROM transactions_details td
            LEFT JOIN products p      ON td.product_id    = p.product_id
            LEFT JOIN transactions t  ON td.transaction_id = t.transaction_id
            WHERE t.status != 'Voided'
            GROUP BY p.category
            ORDER BY total_sales DESC
        ''')
        rows = cursor.fetchall()
        cursor.close()
        db.close()

        grand_total = sum(float(r['total_sales']) for r in rows) or 1  # avoid div/0

        result = []
        for row in rows:
            sales = float(row['total_sales'])
            result.append({
                'category':    row['category'] or 'Uncategorized',
                'total_sales': round(sales, 2),
                'percentage':  round((sales / grand_total) * 100, 1),
            })

        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500