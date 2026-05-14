from flask import Blueprint, request, jsonify
import oracledb
import configparser
from datetime import datetime, timedelta

reports_bp = Blueprint('reports', __name__)

config = configparser.ConfigParser()
config.read('config.ini')

def get_db():
    return oracledb.connect(
        user=config['database']['user'],
        password=config['database']['password'],
        dsn=f"{config['database']['host']}:{config['database']['port']}/{config['database']['service_name']}"
    )


def get_date_range(range_key):
    now = datetime.now()
    end = now.replace(hour=23, minute=59, second=59, microsecond=0)

    if range_key == '7d':
        start    = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        group_by = 'day'
    elif range_key == '30d':
        start    = (now - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        group_by = 'day'
    elif range_key == '3m':
        start    = (now - timedelta(days=89)).replace(hour=0, minute=0, second=0, microsecond=0)
        group_by = 'week'
    elif range_key == '6m':
        start    = (now - timedelta(days=179)).replace(hour=0, minute=0, second=0, microsecond=0)
        group_by = 'week'
    elif range_key == '1y':
        start    = (now - timedelta(days=364)).replace(hour=0, minute=0, second=0, microsecond=0)
        group_by = 'month'
    elif range_key == 'all':
        start    = datetime(2000, 1, 1)
        group_by = 'month'
    else:
        start    = (now - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        group_by = 'day'

    return start, end, group_by


# ── KPI SUMMARY ──────────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/kpi', methods=['GET'])
def get_kpi():
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    duration   = end - start
    prev_end   = start - timedelta(seconds=1)
    prev_start = prev_end - duration

    try:
        db     = get_db()
        cursor = db.cursor()

        # Oracle: table is transaction_details (not transactions_details)
        # BETWEEN works the same; bind vars use :1/:2 style
        cursor.execute('''
            SELECT
                COALESCE(SUM(t.total_amount), 0) AS revenue,
                COUNT(t.transaction_id)           AS transactions,
                COALESCE(SUM(td.profit), 0)       AS profit
            FROM transactions t
            LEFT JOIN transaction_details td ON t.transaction_id = td.transaction_id
            WHERE t.status != 'Voided'
              AND t.transaction_date BETWEEN :1 AND :2
        ''', (start, end))
        current = cursor.fetchone()  # (revenue, transactions, profit)

        cursor.execute('''
            SELECT
                COALESCE(SUM(t.total_amount), 0) AS revenue,
                COALESCE(SUM(td.profit), 0)      AS profit
            FROM transactions t
            LEFT JOIN transaction_details td ON t.transaction_id = td.transaction_id
            WHERE t.status != 'Voided'
              AND t.transaction_date BETWEEN :1 AND :2
        ''', (prev_start, prev_end))
        previous = cursor.fetchone()  # (revenue, profit)

        cursor.execute('''
            SELECT COUNT(*) AS low_stock
            FROM products
            WHERE stock_quantity <= low_stock_threshold
        ''')
        low = cursor.fetchone()

        cursor.close()
        db.close()

        tx_count  = int(current[1])
        revenue   = float(current[0])
        avg_order = revenue / tx_count if tx_count > 0 else 0.0

        return jsonify({
            'revenue':      revenue,
            'transactions': tx_count,
            'avg_order':    round(avg_order, 2),
            'profit':       float(current[2]),
            'low_stock':    int(low[0]),
            'prev_revenue': float(previous[0]),
            'prev_profit':  float(previous[1]),
        }), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── SALES OVER TIME ───────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/sales-over-time', methods=['GET'])
def get_sales_over_time():
    range_key = request.args.get('range', '30d')
    start, end, group_by = get_date_range(range_key)

    # Oracle date formatting — TO_CHAR instead of DATE_FORMAT
    if group_by == 'day':
        group_expr   = "TRUNC(t.transaction_date)"
        select_label = "TO_CHAR(t.transaction_date, 'Mon DD')"
    elif group_by == 'week':
        group_expr   = "TO_CHAR(t.transaction_date, 'IYYY-IW')"
        select_label = "'Wk ' || TO_CHAR(t.transaction_date, 'IW')"
    else:  # month
        group_expr   = "TO_CHAR(t.transaction_date, 'YYYY-MM')"
        select_label = "TO_CHAR(t.transaction_date, 'Mon YYYY')"

    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute(f'''
            SELECT
                {select_label}                   AS label,
                {group_expr}                     AS sort_key,
                COALESCE(SUM(t.total_amount), 0) AS revenue
            FROM transactions t
            WHERE t.status != 'Voided'
              AND t.transaction_date BETWEEN :1 AND :2
            GROUP BY {group_expr}, {select_label}
            ORDER BY sort_key ASC
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {'label': row[0], 'revenue': float(row[2])}
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── TOP SELLING PRODUCTS ──────────────────────────────────────────────────────

@reports_bp.route('/api/reports/top-products', methods=['GET'])
def get_top_products():
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    try:
        db     = get_db()
        cursor = db.cursor()

        # Oracle: FETCH FIRST 5 ROWS ONLY instead of LIMIT 5
        cursor.execute('''
            SELECT
                p.product_name                AS name,
                SUM(td.quantity)              AS units_sold,
                COALESCE(SUM(td.subtotal), 0) AS revenue
            FROM transaction_details td
            JOIN transactions t ON td.transaction_id = t.transaction_id
            JOIN products p     ON td.product_id     = p.product_id
            WHERE t.status != 'Voided'
              AND t.transaction_date BETWEEN :1 AND :2
            GROUP BY p.product_id, p.product_name
            ORDER BY units_sold DESC
            FETCH FIRST 5 ROWS ONLY
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {
                'name':       row[0],
                'units_sold': int(row[1]),
                'revenue':    float(row[2]),
            }
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── STOCK LEVELS ──────────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/stock-levels', methods=['GET'])
def get_stock_levels():
    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute('''
            SELECT product_name AS name, stock_quantity AS qty, low_stock_threshold AS threshold
            FROM products
            ORDER BY stock_quantity ASC
        ''')
        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {
                'name':      row[0],
                'qty':       int(row[1]),
                'threshold': int(row[2]),
            }
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── SALES BY CATEGORY ─────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/sales-by-category', methods=['GET'])
def get_sales_by_category():
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute('''
            SELECT
                p.category                       AS category,
                COALESCE(SUM(td.subtotal), 0)    AS revenue
            FROM transaction_details td
            JOIN transactions t ON td.transaction_id = t.transaction_id
            JOIN products p     ON td.product_id     = p.product_id
            WHERE t.status != 'Voided'
              AND t.transaction_date BETWEEN :1 AND :2
            GROUP BY p.category
            ORDER BY revenue DESC
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {'category': row[0], 'revenue': float(row[1])}
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── PROFIT ANALYSIS ───────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/profit-analysis', methods=['GET'])
def get_profit_analysis():
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute('''
            SELECT
                p.product_name                    AS name,
                COALESCE(SUM(td.subtotal), 0)     AS revenue,
                COALESCE(SUM(td.cost_at_sale), 0) AS cost,
                COALESCE(SUM(td.profit), 0)       AS profit
            FROM transaction_details td
            JOIN transactions t ON td.transaction_id = t.transaction_id
            JOIN products p     ON td.product_id     = p.product_id
            WHERE t.status != 'Voided'
              AND t.transaction_date BETWEEN :1 AND :2
            GROUP BY p.product_id, p.product_name
            ORDER BY profit DESC
            FETCH FIRST 10 ROWS ONLY
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {
                'name':    row[0],
                'revenue': float(row[1]),
                'cost':    float(row[2]),
                'profit':  float(row[3]),
            }
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500