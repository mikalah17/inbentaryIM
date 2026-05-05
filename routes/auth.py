from flask import Blueprint, request, jsonify, session
import mysql.connector
import bcrypt
import configparser

auth_bp = Blueprint('auth', __name__)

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


@auth_bp.route('/api/register', methods=['POST'])
def register():
    data      = request.get_json()
    full_name = data.get('name', '').strip()
    email     = data.get('email', '').strip().lower()
    username  = data.get('username', '').strip().lower()
    password  = data.get('password', '')

    if not full_name or not email or not username or not password:
        return jsonify({'message': 'All fields are required.'}), 400

    if len(password) < 8:
        return jsonify({'message': 'Password must be at least 8 characters.'}), 400

    hashed = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt())

    try:
        db     = get_db()
        cursor = db.cursor()

        # Check username taken
        cursor.execute('SELECT user_id FROM users WHERE username = %s', (username,))
        if cursor.fetchone():
            return jsonify({'message': 'Username is already taken.'}), 409

        # Check email taken
        cursor.execute('SELECT user_id FROM users WHERE email = %s', (email,))
        if cursor.fetchone():
            return jsonify({'message': 'An account with that email already exists.'}), 409

        cursor.execute(
            'INSERT INTO users (username, email, password, role, full_name) VALUES (%s, %s, %s, %s, %s)',
            (username, email, hashed.decode('utf-8'), 'user', full_name)  # changed 'staff' to 'user'
        )
        db.commit()

        cursor.execute('SELECT user_id, role FROM users WHERE username = %s', (username,))
        user = cursor.fetchone()
        new_user_id = user[0]

        session['user_id']  = new_user_id
        session['username'] = username
        session['role']     = user[1]

        # Audit: account created
        log_audit(cursor, new_user_id, 'User Authentication',
                  f'New account created — username: "{username}", full name: "{full_name}", role: user.')  # updated log
        db.commit()

        cursor.close()
        db.close()

        return jsonify({'message': 'Account created.', 'username': username, 'role': user[1]}), 201  # added role

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


@auth_bp.route('/api/login', methods=['POST'])
def login():
    data       = request.get_json()
    identifier = data.get('identifier', '').strip().lower()
    password   = data.get('password', '')

    if not identifier or not password:
        return jsonify({'message': 'All fields are required.'}), 400

    try:
        db     = get_db()
        cursor = db.cursor()

        # Accept either email or username
        cursor.execute(
            'SELECT user_id, password, role, username FROM users WHERE email = %s OR username = %s',
            (identifier, identifier)
        )
        user = cursor.fetchone()

        if not user or not bcrypt.checkpw(password.encode('utf-8'), user[1].encode('utf-8')):
            failed_user_id = user[0] if user else None
            log_audit(cursor, failed_user_id, 'User Authentication',
                      f'Failed login attempt — identifier: "{identifier}".')
            db.commit()
            cursor.close()
            db.close()
            return jsonify({'message': 'Invalid credentials.'}), 401

        session['user_id']  = user[0]
        session['username'] = user[3]
        session['role']     = user[2]

        # Audit: successful login
        log_audit(cursor, user[0], 'User Authentication',
                  f'User "{user[3]}" logged in successfully.')
        db.commit()

        cursor.close()
        db.close()

        return jsonify({'message': 'Logged in.', 'username': user[3], 'role': user[2]}), 200  # added role

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


@auth_bp.route('/api/logout', methods=['POST'])
def logout():
    user_id  = session.get('user_id')
    username = session.get('username', 'Unknown')

    try:
        if user_id:
            db     = get_db()
            cursor = db.cursor()
            log_audit(cursor, user_id, 'User Authentication',
                      f'User "{username}" logged out.')
            db.commit()
            cursor.close()
            db.close()
    except Exception as e:
        import traceback
        traceback.print_exc()
    finally:
        session.clear()

    return jsonify({'message': 'Logged out.'}), 200