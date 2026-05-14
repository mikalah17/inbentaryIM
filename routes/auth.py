from flask import Blueprint, request, jsonify, session
from flask_mail import Mail, Message
import oracledb
import bcrypt
import configparser
import random
import string
from datetime import datetime, timedelta

auth_bp = Blueprint('auth', __name__)

config = configparser.ConfigParser()
config.read('config.ini')

# ── Mail setup ──
mail = Mail()

def init_mail(app):
    app.config['MAIL_SERVER']         = config['mail']['server']
    app.config['MAIL_PORT']           = int(config['mail']['port'])
    app.config['MAIL_USE_TLS']        = True
    app.config['MAIL_USERNAME']       = config['mail']['username']
    app.config['MAIL_PASSWORD']       = config['mail']['password']
    app.config['MAIL_DEFAULT_SENDER'] = config['mail']['username']
    mail.init_app(app)

def get_db():
    return oracledb.connect(
        user=config['database']['user'],
        password=config['database']['password'],
        dsn=f"{config['database']['host']}:{config['database']['port']}/{config['database']['service_name']}"
    )

def log_audit(cursor, user_id, module_name, action_details):
    # Oracle: table is audit_logs, timestamp_col uses SYSTIMESTAMP, no %s placeholders
    cursor.execute(
        '''INSERT INTO audit_logs (user_id, module_name, action_details, timestamp_col)
           VALUES (:1, :2, :3, SYSTIMESTAMP)''',
        (user_id, module_name, action_details)
    )

def generate_code():
    return ''.join(random.choices(string.digits, k=6))

def send_verification_email(to_email, code):
    msg = Message(
        subject='Your inBENTAry verification code',
        recipients=[to_email]
    )
    msg.body = (
        f'Your inBENTAry verification code is: {code}\n\n'
        f'It expires in 10 minutes.\n\n'
        f'If you did not create an account, ignore this email.'
    )
    mail.send(msg)


# ── Register ──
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

        cursor.execute('SELECT user_id FROM users WHERE username = :1', (username,))
        if cursor.fetchone():
            return jsonify({'message': 'Username is already taken.'}), 409

        cursor.execute('SELECT user_id FROM users WHERE email = :1', (email,))
        if cursor.fetchone():
            return jsonify({'message': 'An account with that email already exists.'}), 409

        cursor.execute(
            '''INSERT INTO users (username, email, password, role, full_name)
               VALUES (:1, :2, :3, :4, :5)''',
            (username, email, hashed.decode('utf-8'), 'user', full_name)
        )
        db.commit()

        cursor.execute('SELECT user_id, role FROM users WHERE username = :1', (username,))
        user = cursor.fetchone()
        new_user_id = user[0]
        role        = user[1]

        # ── Generate and store verification code ──
        code    = generate_code()
        expires = datetime.utcnow() + timedelta(minutes=10)

        # Oracle has no ON DUPLICATE KEY UPDATE — use MERGE instead
        cursor.execute(
            '''MERGE INTO email_verifications ev
               USING (SELECT :1 AS email FROM dual) src
               ON (ev.email = src.email)
               WHEN MATCHED THEN
                   UPDATE SET code = :2, expires_at = :3
               WHEN NOT MATCHED THEN
                   INSERT (user_id, email, code, expires_at)
                   VALUES (:4, :5, :6, :7)''',
            (email, code, expires, new_user_id, email, code, expires)
        )
        db.commit()

        send_verification_email(email, code)

        log_audit(cursor, new_user_id, 'User Authentication',
                  f'New account created — username: "{username}", full name: "{full_name}", role: user.')
        db.commit()
        cursor.close()
        db.close()

        return jsonify({'message': 'Account created.', 'username': username, 'role': role}), 201

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── Verify email ──
@auth_bp.route('/api/verify-email', methods=['POST'])
def verify_email():
    data  = request.get_json()
    email = data.get('email', '').strip().lower()
    code  = data.get('code', '').strip()

    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute(
            'SELECT code, expires_at FROM email_verifications WHERE email = :1',
            (email,)
        )
        row = cursor.fetchone()

        if not row:
            return jsonify({'message': 'No verification code found for this email.'}), 400
        if row[0].strip() != code:   # CHAR(6) in Oracle may have trailing spaces
            return jsonify({'message': 'Incorrect code. Please try again.'}), 400
        if row[1] < datetime.utcnow():
            return jsonify({'message': 'Code has expired. Please request a new one.'}), 400

        cursor.execute('UPDATE users SET is_verified = 1 WHERE email = :1', (email,))
        cursor.execute('DELETE FROM email_verifications WHERE email = :1', (email,))
        db.commit()

        cursor.execute('SELECT user_id, username, role FROM users WHERE email = :1', (email,))
        user = cursor.fetchone()

        session['user_id']  = user[0]
        session['username'] = user[1]
        session['role']     = user[2]

        cursor.close()
        db.close()
        return jsonify({'message': 'Email verified.', 'role': user[2]}), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── Resend verification ──
@auth_bp.route('/api/resend-verification', methods=['POST'])
def resend_verification():
    data  = request.get_json()
    email = data.get('email', '').strip().lower()

    try:
        db     = get_db()
        cursor = db.cursor()

        cursor.execute('SELECT user_id FROM users WHERE email = :1', (email,))
        user = cursor.fetchone()
        if not user:
            return jsonify({'message': 'Email not found.'}), 404

        code    = generate_code()
        expires = datetime.utcnow() + timedelta(minutes=10)

        # Oracle MERGE instead of ON DUPLICATE KEY UPDATE
        cursor.execute(
            '''MERGE INTO email_verifications ev
               USING (SELECT :1 AS email FROM dual) src
               ON (ev.email = src.email)
               WHEN MATCHED THEN
                   UPDATE SET code = :2, expires_at = :3
               WHEN NOT MATCHED THEN
                   INSERT (user_id, email, code, expires_at)
                   VALUES (:4, :5, :6, :7)''',
            (email, code, expires, user[0], email, code, expires)
        )
        db.commit()
        cursor.close()
        db.close()

        send_verification_email(email, code)
        return jsonify({'message': 'Code resent.'}), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── Login ──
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

        cursor.execute(
            '''SELECT user_id, password, role, username, is_verified
               FROM users
               WHERE email = :1 OR username = :2''',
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

        if not user[4]:  # is_verified check
            return jsonify({'message': 'Please verify your email before logging in.'}), 403

        session['user_id']  = user[0]
        session['username'] = user[3]
        session['role']     = user[2]

        log_audit(cursor, user[0], 'User Authentication',
                  f'User "{user[3]}" logged in successfully.')
        db.commit()
        cursor.close()
        db.close()

        return jsonify({'message': 'Logged in.', 'username': user[3], 'role': user[2]}), 200

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'message': str(e)}), 500


# ── Logout ──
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