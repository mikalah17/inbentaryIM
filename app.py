from flask import Flask, render_template, send_from_directory, request, jsonify, redirect, session
from flask_cors import CORS
import configparser
import subprocess
import os

config = configparser.ConfigParser()
config_path = os.path.join(os.path.dirname(__file__), 'config.ini')

if not os.path.exists(config_path):
    print(f"CRITICAL ERROR: config.ini not found at {config_path}")
    config['app'] = {'secret_key': 'fallback-key', 'debug': 'True'}
else:
    config.read(config_path)

app = Flask(__name__, template_folder='templates', static_folder='static')

try:
    app.secret_key = config['app'].get('secret_key', 'default-dev-key-123')
except KeyError:
    app.secret_key = 'emergency-fallback-key'
    print("WARNING: [app] section missing in config.ini. Using fallback secret key.")

CORS(app)

# Combined your teammate's mail init with the auth blueprint
from routes.auth import auth_bp, init_mail
app.register_blueprint(auth_bp)
init_mail(app)

from routes.products import products_bp
app.register_blueprint(products_bp)

from routes.transactions import transactions_bp
app.register_blueprint(transactions_bp)

from routes.reports import reports_bp
app.register_blueprint(reports_bp)

from routes.audit import audit_bp
app.register_blueprint(audit_bp)

from routes.dashboard import dashboard_bp
app.register_blueprint(dashboard_bp)

@app.route('/api/download_report/<filename>')
def download_report(filename):
    report_dir = os.path.dirname(os.path.abspath(__file__))
    return send_from_directory(report_dir, filename, as_attachment=True)

@app.route('/api/cli', methods=['POST'])
def run_cli():
    data = request.get_json()
    command_text = data.get('command', '').strip()
    
    if not command_text:
        return jsonify({'output': 'No command entered.'})

    cmd_parts = command_text.split()
    cp_sep = ';' if os.name == 'nt' else ':'
    classpath = f"cli/jbcrypt-0.4.jar{cp_sep}cli/mysql-connector-j-9.7.0.jar{cp_sep}cli/."

    try:
        result = subprocess.run(
            ['java', '-cp', classpath, 'Main'] + cmd_parts,
            capture_output=True,
            text=True,
            timeout=10 
        )
        combined_output = (result.stdout + result.stderr).strip()
        if not combined_output:
            combined_output = "Command executed successfully (No output)."
        return jsonify({'output': combined_output})
    except subprocess.TimeoutExpired:
        return jsonify({'output': "Error: Command timed out after 10 seconds."}), 504
    except Exception as e:
        return jsonify({'output': f"System Error: {str(e)}"}), 500

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/favicon.ico')
def favicon():
    return '', 204

# Added your teammate's dashboard routes with session checks
@app.route('/admindashboard.html')
def admin_dashboard():
    if 'user_id' not in session:
        return redirect('/')
    if session.get('role') != 'admin':
        return redirect('/')
    return render_template('admindashboard.html')

@app.route('/userDashboard.html')
def user_dashboard():
    if 'user_id' not in session:
        return redirect('/')
    return render_template('userDashboard.html')

@app.route('/<path:filename>')
def serve_html(filename):
    if os.path.exists(os.path.join(app.template_folder, filename)):
        return render_template(filename)
    return f"Page {filename} not found", 404

if __name__ == '__main__':
    is_debug = True
    if 'app' in config:
        is_debug = config['app'].getboolean('debug', fallback=True)
    app.run(debug=is_debug)