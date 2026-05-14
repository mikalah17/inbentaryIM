from flask import Blueprint, request, jsonify, session
import oracledb
import configparser

transactions_bp = Blueprint('transactions', __name__)

config = configparser.ConfigParser()
config.read('config.ini')


def get_db():
    return oracledb.connect(
        user=config['database']['user'],
        password=config['database']['password'],
        dsn=f"{config['database']['host']}:{config['database']['port']}/{config['database']['service_name']}"
    )


def log_audit(cursor, user_id, module_name, action_details):
    cursor.execute(
        '''INSERT INTO audit_logs (user_id, module_name, action_details, timestamp_col)
           VALUES (:1, :2, :3, SYSTIMESTAMP)''',
        (user_id, module_name, action_details)
    )


# ── GET ALL TRANSACTIONS ─────────────────────────────────────────────────────

@transactions_bp.route('/api/transactions', methods=['GET'])
def get_transactions():
    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute('''
            SELECT
                t.transaction_id,
                u.username,
                t.transaction_date,
                t.total_amount,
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

        tx_ids = [row[0] for row in txs]

        # Oracle IN-list with positional bind vars
        binds    = {f'id{i}': tx_ids[i] for i in range(len(tx_ids))}
        in_clause = ', '.join(f':id{i}' for i in range(len(tx_ids)))

        cursor.execute(f'''
            SELECT
                td.detail_id,
                td.transaction_id,
                p.product_name,
                td.quantity,
                td.subtotal,
                td.subtotal / td.quantity AS price
            FROM transaction_details td
            LEFT JOIN products p ON td.product_id = p.product_id
            WHERE td.transaction_id IN ({in_clause})
            ORDER BY td.detail_id ASC
        ''', binds)
        all_items = cursor.fetchall()

        cursor.close()
        db.close()

        items_by_tx = {}
        for item in all_items:
            tid = item[1]
            if tid not in items_by_tx:
                items_by_tx[tid] = []
            items_by_tx[tid].append({
                'id':     item[0],
                'name':   item[2] or '(deleted product)',
                'amount': item[3],
                'price':  float(item[5]) if item[5] else 0.0,
            })

        result = []
        for tx in txs:
            ts     = tx[2]
            ts_str = ts.strftime('%a, %d %b %Y %H:%M:%S GMT') if hasattr(ts, 'strftime') else str(ts)
            result.append({
                'id':        tx[0],
                'user':      tx[1] or 'Unknown',
                'timestamp': ts_str,
                'total':     float(tx[3]) if tx[3] else 0.0,
                'status':    tx[4],
                'items':     items_by_tx.get(tx[0], []),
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
        cursor = db.cursor()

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
                'SELECT product_id, product_name, price, cost, stock_quantity FROM products WHERE product_id = :1',
                (product_id,)
            )
            product = cursor.fetchone()

            if not product:
                cursor.close()
                db.close()
                return jsonify({'message': f'Product ID {product_id} not found.'}), 404

            # product indices: 0=product_id, 1=product_name, 2=price, 3=cost, 4=stock_quantity
            if product[4] < quantity:
                cursor.close()
                db.close()
                return jsonify({
                    'message': f'Not enough stock for "{product[1]}". '
                               f'Available: {product[4]}, requested: {quantity}.'
                }), 400

            subtotal     = float(product[2]) * quantity
            cost_at_sale = float(product[3]) * quantity
            profit       = subtotal - cost_at_sale
            total       += subtotal

            line_items.append({
                'product_id':   product_id,
                'product_name': product[1],
                'quantity':     quantity,
                'subtotal':     subtotal,
                'cost_at_sale': cost_at_sale,
                'profit':       profit,
            })

        # RETURNING ... INTO to get the new transaction_id
        out_id = cursor.var(int)
        cursor.execute(
            'INSERT INTO transactions (user_id, total_amount, status) VALUES (:1, :2, :3) RETURNING transaction_id INTO :4',
            (user_id, total, 'Normal', out_id)
        )
        transaction_id = out_id.getvalue()[0]

        item_summary = ', '.join(
            f'{li["quantity"]}x {li["product_name"]}'
            for li in line_items
        )

        for li in line_items:
            cursor.execute('''
                INSERT INTO transaction_details
                    (transaction_id, product_id, quantity, subtotal, cost_at_sale, profit)
                VALUES (:1, :2, :3, :4, :5, :6)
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
                SET stock_quantity = stock_quantity - :1
                WHERE product_id = :2
            ''', (li['quantity'], li['product_id']))

            cursor.execute('''
                INSERT INTO inventory_logs (product_id, user_id, change_amount, action_type)
                VALUES (:1, :2, :3, :4)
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
        cursor = db.cursor()

        cursor.execute(
            'SELECT status, total_amount FROM transactions WHERE transaction_id = :1',
            (transaction_id,)
        )
        tx = cursor.fetchone()

        if not tx:
            cursor.close()
            db.close()
            return jsonify({'message': 'Transaction not found.'}), 404

        # tx[0] = status, tx[1] = total_amount
        if tx[0] == 'Voided':
            cursor.close()
            db.close()
            return jsonify({'message': 'Transaction is already voided.'}), 400

        cursor.execute(
            'UPDATE transactions SET status = :1 WHERE transaction_id = :2',
            ('Voided', transaction_id)
        )

        log_audit(cursor, user_id, 'Transaction Management',
                  f'User "{username}" voided transaction ID {transaction_id} '
                  f'(total: ₱{float(tx[1]):.2f}).')

        db.commit()
        cursor.close()
        db.close()

        return jsonify({'message': 'Transaction voided.'}), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500