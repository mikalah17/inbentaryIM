from flask import Flask, render_template, send_from_directory
from flask_cors import CORS
import configparser
import subprocess

config = configparser.ConfigParser()
config.read('config.ini')

app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = config['app']['secret_key']
CORS(app)

from routes.auth import auth_bp
app.register_blueprint(auth_bp)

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

@app.route('/api/cli', methods=['POST'])
def run_cli():
    command = request.json.get('command', '').strip()
    if not command:
        return jsonify({'error': 'No command provided'}), 400
    try:
        result = subprocess.run(
            ['java', '-jar', 'cli/cli.jar', command],
            capture_output=True, text=True, timeout=10
        )
        return jsonify({'output': result.stdout or result.stderr})
    except subprocess.TimeoutExpired:
        return jsonify({'error': 'Command timed out.'}), 408
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/<path:filename>')
def serve_html(filename):
    return render_template(filename)

if __name__ == '__main__':
    app.run(debug=config['app'].getboolean('debug'))