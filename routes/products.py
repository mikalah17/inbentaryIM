from flask import Blueprint, request, jsonify, session
import oracledb
import configparser

products_bp = Blueprint('products', __name__)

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


# ── CATEGORIES ──────────────────────────────────────────────────────────────

@products_bp.route('/api/categories', methods=['GET'])
def get_categories():
    try:
        db     = get_db()
        cursor = db.cursor()
        cursor.execute('SELECT DISTINCT category FROM products ORDER BY category ASC')
        rows = [row[0] for row in cursor.fetchall()]
        cursor.close()
        db.close()
        return jsonify(rows), 200
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── PRODUCTS ─────────────────────────────────────────────────────────────────

@products_bp.route('/api/products', methods=['GET'])
def get_products():
    try:
        db     = get_db()
        cursor = db.cursor()
        cursor.execute('''
            SELECT product_id, product_name, category, cost, price,
                   stock_quantity, low_stock_threshold
            FROM products
            ORDER BY product_id
        ''')
        columns  = [col[0].lower() for col in cursor.description]
        products = [dict(zip(columns, row)) for row in cursor.fetchall()]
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

        # Oracle: use RETURNING INTO to get the generated primary key
        new_id_var = cursor.var(oracledb.NUMBER)
        cursor.execute(
            '''INSERT INTO products (product_name, category, cost, price, stock_quantity, low_stock_threshold)
               VALUES (:1, :2, :3, :4, :5, :6)
               RETURNING product_id INTO :7''',
            (name, category, cost, price, stock, reorder, new_id_var)
        )
        new_id = int(new_id_var.getvalue()[0])
        db.commit()

        if user_id:
            cursor.execute(
                '''INSERT INTO inventory_logs (product_id, user_id, change_amount, action_type, log_date)
                   VALUES (:1, :2, :3, :4, SYSDATE)''',
                (new_id, user_id, stock, 'ADD')
            )

        log_audit(cursor, user_id, 'Product Management',
                  f'User "{username}" added new product "{name}" '
                  f'(ID {new_id}) — category: {category}, '
                  f'price: {price}, cost: {cost}, initial stock: {stock}.')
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

        cursor.execute(
            '''SELECT product_name, category, cost, price, stock_quantity, low_stock_threshold
               FROM products WHERE product_id = :1''',
            (product_id,)
        )
        old = cursor.fetchone()
        if not old:
            cursor.close()
            db.close()
            return jsonify({'message': 'Product not found.'}), 404

        old_name, old_cat, old_cost, old_price, old_stock, old_reorder = old

        cursor.execute(
            '''UPDATE products
               SET product_name = :1, category = :2, cost = :3, price = :4,
                   stock_quantity = :5, low_stock_threshold = :6
               WHERE product_id = :7''',
            (name, category, cost, price, stock, reorder, product_id)
        )
        db.commit()

        changes = []
        if name     != old_name:                 changes.append(f'name: "{old_name}" → "{name}"')
        if category != old_cat:                  changes.append(f'category: "{old_cat}" → "{category}"')
        if float(cost)  != float(old_cost):      changes.append(f'cost: {old_cost} → {cost}')
        if float(price) != float(old_price):     changes.append(f'price: {old_price} → {price}')
        if reorder  != old_reorder:              changes.append(f'reorder level: {old_reorder} → {reorder}')

        stock_diff = stock - old_stock
        if stock_diff != 0:
            direction = 'increased' if stock_diff > 0 else 'decreased'
            changes.append(f'stock {direction} by {abs(stock_diff)} ({old_stock} → {stock})')

            if user_id:
                cursor.execute(
                    '''INSERT INTO inventory_logs (product_id, user_id, change_amount, action_type, log_date)
                       VALUES (:1, :2, :3, :4, SYSDATE)''',
                    (product_id, user_id, stock_diff, 'ADJUST')
                )

            log_audit(cursor, user_id, 'Product Management',
                      f'User "{username}" manually adjusted stock for "{name}" '
                      f'(ID {product_id}): {old_stock} → {stock} '
                      f'({"+" if stock_diff > 0 else ""}{stock_diff} units).')

        non_stock_changes = [c for c in changes if 'stock' not in c]
        if non_stock_changes:
            log_audit(cursor, user_id, 'Product Management',
                      f'User "{username}" edited product "{name}" (ID {product_id}). '
                      f'Changes: {"; ".join(non_stock_changes)}.')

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