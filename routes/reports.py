from flask import Blueprint, request, jsonify
import mysql.connector
import configparser
from datetime import datetime, timedelta

reports_bp = Blueprint('reports', __name__)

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


def get_date_range(range_key):
    """
    Returns (start_date, end_date, group_by) for a given range key.
    group_by is one of: 'day', 'week', 'month'
    """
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
        # Default: 30 days
        start    = (now - timedelta(days=29)).replace(hour=0, minute=0, second=0, microsecond=0)
        group_by = 'day'

    return start, end, group_by


# ── KPI SUMMARY ──────────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/kpi', methods=['GET'])
def get_kpi():
    """
    Returns top-level KPI numbers for the selected range.

    Query param: range = 7d | 30d | 3m | 6m | 1y | all

    Response:
    {
      "revenue":       12345.67,   -- total revenue (non-voided)
      "transactions":  42,         -- count of non-voided transactions
      "avg_order":     293.94,     -- average order value
      "low_stock":     3,          -- products below their low_stock_threshold
      "profit":        4321.00,    -- total profit (non-voided)
      "prev_revenue":  9876.00,    -- revenue in the previous equal period (for % change)
      "prev_profit":   3200.00
    }
    """
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    # Previous period: same duration, immediately before start
    duration  = end - start
    prev_end   = start - timedelta(seconds=1)
    prev_start = prev_end - duration

    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        # Current period revenue, transaction count, profit
        cursor.execute('''
            SELECT
                COALESCE(SUM(t.total_amount), 0)  AS revenue,
                COUNT(t.transaction_id)            AS transactions,
                COALESCE(SUM(td.profit), 0)        AS profit
            FROM transactions t
            LEFT JOIN transactions_details td ON t.transaction_id = td.transaction_id
            WHERE t.status != 'Voided'
              AND t.timestamp BETWEEN %s AND %s
        ''', (start, end))
        current = cursor.fetchone()

        # Previous period revenue + profit
        cursor.execute('''
            SELECT
                COALESCE(SUM(t.total_amount), 0) AS revenue,
                COALESCE(SUM(td.profit), 0)      AS profit
            FROM transactions t
            LEFT JOIN transactions_details td ON t.transaction_id = td.transaction_id
            WHERE t.status != 'Voided'
              AND t.timestamp BETWEEN %s AND %s
        ''', (prev_start, prev_end))
        previous = cursor.fetchone()

        # Low stock count (no date filter — current snapshot)
        cursor.execute('''
            SELECT COUNT(*) AS low_stock
            FROM products
            WHERE stock_quantity <= low_stock_threshold
        ''')
        low = cursor.fetchone()

        cursor.close()
        db.close()

        tx_count  = int(current['transactions'])
        revenue   = float(current['revenue'])
        avg_order = revenue / tx_count if tx_count > 0 else 0.0

        return jsonify({
            'revenue':      revenue,
            'transactions': tx_count,
            'avg_order':    round(avg_order, 2),
            'profit':       float(current['profit']),
            'low_stock':    int(low['low_stock']),
            'prev_revenue': float(previous['revenue']),
            'prev_profit':  float(previous['profit']),
        }), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── SALES OVER TIME ───────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/sales-over-time', methods=['GET'])
def get_sales_over_time():
    """
    Returns daily/weekly/monthly revenue buckets for the line chart.

    Query param: range = 7d | 30d | 3m | 6m | 1y | all

    Response:
    [
      { "label": "Apr 29", "revenue": 520.00 },
      ...
    ]
    """
    range_key = request.args.get('range', '30d')
    start, end, group_by = get_date_range(range_key)

    if group_by == 'day':
        date_format  = '%b %d'
        group_expr   = "DATE(t.timestamp)"
        select_label = "DATE_FORMAT(DATE(t.timestamp), '%b %d')"
    elif group_by == 'week':
        date_format  = 'Week %v'
        group_expr   = "YEARWEEK(t.timestamp, 1)"
        select_label = "CONCAT('Wk ', WEEK(t.timestamp, 1))"
    else:  # month
        date_format  = '%b %Y'
        group_expr   = "DATE_FORMAT(t.timestamp, '%Y-%m')"
        select_label = "DATE_FORMAT(t.timestamp, '%b %Y')"

    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute(f'''
            SELECT
                {select_label}         AS label,
                {group_expr}           AS sort_key,
                COALESCE(SUM(t.total_amount), 0) AS revenue
            FROM transactions t
            WHERE t.status != 'Voided'
              AND t.timestamp BETWEEN %s AND %s
            GROUP BY sort_key, label
            ORDER BY sort_key ASC
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {'label': row['label'], 'revenue': float(row['revenue'])}
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── TOP SELLING PRODUCTS ──────────────────────────────────────────────────────

@reports_bp.route('/api/reports/top-products', methods=['GET'])
def get_top_products():
    """
    Returns top 5 products by units sold (with revenue included for tooltip).

    Query param: range = 7d | 30d | 3m | 6m | 1y | all

    Response:
    [
      { "name": "Piyaya", "units_sold": 42, "revenue": 2646.00 },
      ...
    ]
    """
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute('''
            SELECT
                p.product_name                   AS name,
                SUM(td.quantity)                 AS units_sold,
                COALESCE(SUM(td.subtotal), 0)    AS revenue
            FROM transactions_details td
            JOIN transactions t ON td.transaction_id = t.transaction_id
            JOIN products p     ON td.product_id     = p.product_id
            WHERE t.status != 'Voided'
              AND t.timestamp BETWEEN %s AND %s
            GROUP BY p.product_id, p.product_name
            ORDER BY units_sold DESC
            LIMIT 5
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {
                'name':       row['name'],
                'units_sold': int(row['units_sold']),
                'revenue':    float(row['revenue']),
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
    """
    Current stock snapshot for all products. No date range — always live.

    Response:
    [
      { "name": "Piyaya", "qty": 12, "threshold": 5 },
      ...
    ]
    """
    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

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
                'name':      row['name'],
                'qty':       int(row['qty']),
                'threshold': int(row['threshold']),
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
    """
    Revenue per product category for the pie chart.

    Query param: range = 7d | 30d | 3m | 6m | 1y | all

    Response:
    [
      { "category": "Beverages", "revenue": 3840.00 },
      ...
    ]
    """
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute('''
            SELECT
                p.category                       AS category,
                COALESCE(SUM(td.subtotal), 0)    AS revenue
            FROM transactions_details td
            JOIN transactions t ON td.transaction_id = t.transaction_id
            JOIN products p     ON td.product_id     = p.product_id
            WHERE t.status != 'Voided'
              AND t.timestamp BETWEEN %s AND %s
            GROUP BY p.category
            ORDER BY revenue DESC
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {'category': row['category'], 'revenue': float(row['revenue'])}
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── PROFIT ANALYSIS ───────────────────────────────────────────────────────────

@reports_bp.route('/api/reports/profit-analysis', methods=['GET'])
def get_profit_analysis():
    """
    Top 10 most profitable products for the horizontal bar chart.

    Query param: range = 7d | 30d | 3m | 6m | 1y | all

    Response:
    [
      { "name": "Piyaya", "revenue": 9940.00, "cost": 5680.00, "profit": 4260.00 },
      ...
    ]
    """
    range_key = request.args.get('range', '30d')
    start, end, _ = get_date_range(range_key)

    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute('''
            SELECT
                p.product_name                        AS name,
                COALESCE(SUM(td.subtotal), 0)         AS revenue,
                COALESCE(SUM(td.cost_at_sale), 0)     AS cost,
                COALESCE(SUM(td.profit), 0)           AS profit
            FROM transactions_details td
            JOIN transactions t ON td.transaction_id = t.transaction_id
            JOIN products p     ON td.product_id     = p.product_id
            WHERE t.status != 'Voided'
              AND t.timestamp BETWEEN %s AND %s
            GROUP BY p.product_id, p.product_name
            ORDER BY profit DESC
            LIMIT 10
        ''', (start, end))

        rows = cursor.fetchall()
        cursor.close()
        db.close()

        return jsonify([
            {
                'name':    row['name'],
                'revenue': float(row['revenue']),
                'cost':    float(row['cost']),
                'profit':  float(row['profit']),
            }
            for row in rows
        ]), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500