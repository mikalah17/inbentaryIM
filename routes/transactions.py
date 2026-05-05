from flask import Blueprint, request, jsonify, session
import mysql.connector
import configparser

transactions_bp = Blueprint('transactions', __name__)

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

def log_audit(cursor, user_id, module_name, action_details):
    """Helper — insert one audit row. cursor must already be open."""
    cursor.execute(
        'INSERT INTO audit (user_id, module_name, action_details) VALUES (%s, %s, %s)',
        (user_id, module_name, action_details)
    )


# ── MIGRATION NOTE ───────────────────────────────────────────────────────────
# Run this once on your DB before using this module:
#
#   ALTER TABLE transactions
#       ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'Normal';
#
# ─────────────────────────────────────────────────────────────────────────────


# ── GET ALL TRANSACTIONS ─────────────────────────────────────────────────────

@transactions_bp.route('/api/transactions', methods=['GET'])
def get_transactions():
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
            ORDER BY t.transaction_id DESC
        ''')
        txs = cursor.fetchall()

        if not txs:
            cursor.close()
            db.close()
            return jsonify([]), 200

        tx_ids = [tx['id'] for tx in txs]
        fmt    = ','.join(['%s'] * len(tx_ids))
        cursor.execute(f'''
            SELECT
                td.detail_id      AS id,
                td.transaction_id,
                p.product_name    AS name,
                td.quantity       AS amount,
                td.subtotal,
                (td.subtotal / td.quantity) AS price
            FROM transactions_details td
            LEFT JOIN products p ON td.product_id = p.product_id
            WHERE td.transaction_id IN ({fmt})
            ORDER BY td.detail_id ASC
        ''', tx_ids)
        all_items = cursor.fetchall()
        cursor.close()
        db.close()

        items_by_tx = {}
        for item in all_items:
            tid = item['transaction_id']
            if tid not in items_by_tx:
                items_by_tx[tid] = []
            items_by_tx[tid].append({
                'id':     item['id'],
                'name':   item['name'] or '(deleted product)',
                'amount': item['amount'],
                'price':  float(item['price']) if item['price'] else 0.0,
            })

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
                'items':     items_by_tx.get(tx['id'], []),
            })

        return jsonify(result), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── LOG NEW TRANSACTION ───────────────────────────────────────────────────────

@transactions_bp.route('/api/transactions', methods=['POST'])
def log_transaction():
    data  = request.get_json()
    items = data.get('items', [])

    if not items:
        return jsonify({'message': 'At least one item is required.'}), 400

    user_id  = session.get('user_id')
    username = session.get('username', 'Unknown')

    if not user_id:
        return jsonify({'message': 'Not authenticated.'}), 401

    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        line_items = []
        total      = 0.0

        for item in items:
            product_id = item.get('product_id')
            quantity   = int(item.get('quantity', 0))

            if not product_id or quantity <= 0:
                cursor.close()
                db.close()
                return jsonify({'message': 'Each item needs a valid product_id and quantity.'}), 400

            cursor.execute(
                'SELECT product_id, product_name, price, cost, stock_quantity FROM products WHERE product_id = %s',
                (product_id,)
            )
            product = cursor.fetchone()

            if not product:
                cursor.close()
                db.close()
                return jsonify({'message': f'Product ID {product_id} not found.'}), 404

            if product['stock_quantity'] < quantity:
                cursor.close()
                db.close()
                return jsonify({
                    'message': f'Not enough stock for "{product["product_name"]}". '
                               f'Available: {product["stock_quantity"]}, requested: {quantity}.'
                }), 400

            subtotal     = float(product['price']) * quantity
            cost_at_sale = float(product['cost'])  * quantity
            profit       = subtotal - cost_at_sale
            total       += subtotal

            line_items.append({
                'product_id':   product_id,
                'product_name': product['product_name'],
                'quantity':     quantity,
                'subtotal':     subtotal,
                'cost_at_sale': cost_at_sale,
                'profit':       profit,
            })

        cursor.close()
        cursor = db.cursor()

        cursor.execute(
            'INSERT INTO transactions (user_id, total_amount, status) VALUES (%s, %s, %s)',
            (user_id, total, 'Normal')
        )
        db.commit()
        transaction_id = cursor.lastrowid

        item_summary = ', '.join(
            f'{li["quantity"]}x {li["product_name"]}'
            for li in line_items
        )

        for li in line_items:
            cursor.execute('''
                INSERT INTO transactions_details
                    (transaction_id, product_id, quantity, subtotal, cost_at_sale, profit)
                VALUES (%s, %s, %s, %s, %s, %s)
            ''', (
                transaction_id,
                li['product_id'],
                li['quantity'],
                li['subtotal'],
                li['cost_at_sale'],
                li['profit'],
            ))

            cursor.execute('''
                UPDATE products
                SET stock_quantity = stock_quantity - %s
                WHERE product_id = %s
            ''', (li['quantity'], li['product_id']))

            cursor.execute('''
                INSERT INTO inventory_logs (product_id, user_id, change_amount, action_type)
                VALUES (%s, %s, %s, %s)
            ''', (li['product_id'], user_id, -li['quantity'], 'SALE'))

        log_audit(cursor, user_id, 'Transaction Management',
                  f'User "{username}" logged transaction ID {transaction_id} — '
                  f'items: {item_summary} — total: ₱{total:.2f}.')

        db.commit()
        cursor.close()
        db.close()

        return jsonify({'message': 'Transaction logged.', 'transaction_id': transaction_id}), 201

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── VOID TRANSACTION ──────────────────────────────────────────────────────────

@transactions_bp.route('/api/transactions/<int:transaction_id>/void', methods=['PUT'])
def void_transaction(transaction_id):
    user_id  = session.get('user_id')
    username = session.get('username', 'Unknown')

    if not user_id:
        return jsonify({'message': 'Not authenticated.'}), 401

    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)

        cursor.execute(
            'SELECT status, total_amount FROM transactions WHERE transaction_id = %s',
            (transaction_id,)
        )
        tx = cursor.fetchone()

        if not tx:
            cursor.close()
            db.close()
            return jsonify({'message': 'Transaction not found.'}), 404

        if tx['status'] == 'Voided':
            cursor.close()
            db.close()
            return jsonify({'message': 'Transaction is already voided.'}), 400

        cursor.close()
        cursor = db.cursor()

        cursor.execute(
            'UPDATE transactions SET status = %s WHERE transaction_id = %s',
            ('Voided', transaction_id)
        )

        log_audit(cursor, user_id, 'Transaction Management',
                  f'User "{username}" voided transaction ID {transaction_id} '
                  f'(total: ₱{float(tx["total_amount"]):.2f}).')

        db.commit()
        cursor.close()
        db.close()

        return jsonify({'message': 'Transaction voided.'}), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500