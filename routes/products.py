from flask import Blueprint, request, jsonify, session
import mysql.connector
import configparser

products_bp = Blueprint('products', __name__)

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


# ── CATEGORIES ──────────────────────────────────────────────────────────────

@products_bp.route('/api/categories', methods=['GET'])
def get_categories():
    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute('SELECT DISTINCT category FROM products ORDER BY category ASC')
        rows = cursor.fetchall()
        cursor.close()
        db.close()
        return jsonify([row['category'] for row in rows]), 200
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── PRODUCTS ─────────────────────────────────────────────────────────────────

@products_bp.route('/api/products', methods=['GET'])
def get_products():
    try:
        db     = get_db()
        cursor = db.cursor(dictionary=True)
        cursor.execute('''
            SELECT product_id, product_name, category, cost, price,
                   stock_quantity, low_stock_threshold
            FROM products
            ORDER BY product_id
        ''')
        products = cursor.fetchall()
        cursor.close()
        db.close()
        return jsonify(products), 200
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


@products_bp.route('/api/products', methods=['POST'])
def add_product():
    data     = request.get_json()
    name     = data.get('name', '').strip()
    category = data.get('category', '').strip()
    cost     = data.get('cost', 0)
    price    = data.get('price', 0)
    stock    = data.get('stock', 0)
    reorder  = data.get('reorder', 0)

    if not name or not category:
        return jsonify({'message': 'Name and category are required.'}), 400

    user_id  = session.get('user_id')
    username = session.get('username', 'Unknown')

    try:
        db     = get_db()
        cursor = db.cursor()
        cursor.execute('''
            INSERT INTO products (product_name, category, cost, price, stock_quantity, low_stock_threshold)
            VALUES (%s, %s, %s, %s, %s, %s)
        ''', (name, category, cost, price, stock, reorder))
        db.commit()
        new_id = cursor.lastrowid

        # Inventory log
        if user_id:
            cursor.execute('''
                INSERT INTO inventory_logs (product_id, user_id, change_amount, action_type)
                VALUES (%s, %s, %s, %s)
            ''', (new_id, user_id, stock, 'ADD'))

        # Audit log
        log_audit(cursor, user_id, 'Product Management',
                  f'User "{username}" added new product "{name}" '
                  f'(ID {new_id}) — category: {category}, '
                  f'price: ₱{price}, cost: ₱{cost}, initial stock: {stock}.')
        db.commit()

        cursor.close()
        db.close()
        return jsonify({'message': 'Product added.', 'product_id': new_id}), 201

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


@products_bp.route('/api/products/<int:product_id>', methods=['PUT'])
def edit_product(product_id):
    data     = request.get_json()
    name     = data.get('name', '').strip()
    category = data.get('category', '').strip()
    cost     = data.get('cost', 0)
    price    = data.get('price', 0)
    stock    = data.get('stock', 0)
    reorder  = data.get('reorder', 0)

    if not name or not category:
        return jsonify({'message': 'Name and category are required.'}), 400

    user_id  = session.get('user_id')
    username = session.get('username', 'Unknown')

    try:
        db     = get_db()
        cursor = db.cursor()

        # Fetch old values to diff against
        cursor.execute('''
            SELECT product_name, category, cost, price, stock_quantity, low_stock_threshold
            FROM products WHERE product_id = %s
        ''', (product_id,))
        old = cursor.fetchone()
        if not old:
            cursor.close()
            db.close()
            return jsonify({'message': 'Product not found.'}), 404

        old_name, old_cat, old_cost, old_price, old_stock, old_reorder = old

        cursor.execute('''
            UPDATE products
            SET product_name=%s, category=%s, cost=%s, price=%s,
                stock_quantity=%s, low_stock_threshold=%s
            WHERE product_id=%s
        ''', (name, category, cost, price, stock, reorder, product_id))
        db.commit()

        # Build a human-readable diff for the audit log
        changes = []
        if name     != old_name:    changes.append(f'name: "{old_name}" → "{name}"')
        if category != old_cat:     changes.append(f'category: "{old_cat}" → "{category}"')
        if float(cost)  != float(old_cost):  changes.append(f'cost: ₱{old_cost} → ₱{cost}')
        if float(price) != float(old_price): changes.append(f'price: ₱{old_price} → ₱{price}')
        if reorder  != old_reorder: changes.append(f'reorder level: {old_reorder} → {reorder}')

        stock_diff = stock - old_stock
        if stock_diff != 0:
            direction = 'increased' if stock_diff > 0 else 'decreased'
            changes.append(
                f'stock {direction} by {abs(stock_diff)} '
                f'({old_stock} → {stock})'
            )

            # Inventory log — only when stock actually changed
            if user_id:
                cursor.execute('''
                    INSERT INTO inventory_logs (product_id, user_id, change_amount, action_type)
                    VALUES (%s, %s, %s, %s)
                ''', (product_id, user_id, stock_diff, 'ADJUST'))

            # Separate, specific audit entry for the stock adjustment
            log_audit(cursor, user_id, 'Product Management',
                      f'User "{username}" manually adjusted stock for "{name}" '
                      f'(ID {product_id}): {old_stock} → {stock} '
                      f'({"+" if stock_diff > 0 else ""}{stock_diff} units).')

        # General edit audit entry (only if something other than stock changed,
        # or if stock changed alongside other fields)
        non_stock_changes = [c for c in changes if 'stock' not in c]
        if non_stock_changes:
            log_audit(cursor, user_id, 'Product Management',
                      f'User "{username}" edited product "{name}" (ID {product_id}). '
                      f'Changes: {"; ".join(non_stock_changes)}.')

        # If absolutely nothing changed, still log so there's a record
        if not changes:
            log_audit(cursor, user_id, 'Product Management',
                      f'User "{username}" opened and saved product "{name}" '
                      f'(ID {product_id}) with no changes.')

        db.commit()
        cursor.close()
        db.close()
        return jsonify({'message': 'Product updated.'}), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500