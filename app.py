from flask import Flask, render_template, request, redirect, url_for, session, jsonify, flash
from datetime import datetime
from functools import wraps
from decimal import Decimal
import uuid
import os
from aws import aws_service
from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'your-secret-key-change-this-in-production')

# Fix for running behind reverse proxy (AWS load balancer)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# Admin credentials
ADMIN_USERNAME = 'admin'
ADMIN_PASSWORD = 'admin123'  # Change this in production!

# Stock database
STOCK_DATABASE = {
    'AAPL': {'name': 'Apple Inc.', 'price': 182.45, 'change': 2.35},
    'GOOGL': {'name': 'Alphabet Inc.', 'price': 140.82, 'change': -1.15},
    'MSFT': {'name': 'Microsoft Corp.', 'price': 380.61, 'change': 3.22},
    'AMZN': {'name': 'Amazon.com Inc.', 'price': 181.92, 'change': -0.88},
    'TSLA': {'name': 'Tesla Inc.', 'price': 238.45, 'change': 5.67},
    'META': {'name': 'Meta Platforms', 'price': 485.72, 'change': 8.34},
    'NFLX': {'name': 'Netflix Inc.', 'price': 247.18, 'change': -2.10},
    'NVIDIA': {'name': 'NVIDIA Corp.', 'price': 875.29, 'change': 12.45},
}

def convert_decimals(obj):
    """Recursively convert all Decimal objects to float/int"""
    if isinstance(obj, list):
        return [convert_decimals(item) for item in obj]
    elif isinstance(obj, dict):
        return {key: convert_decimals(val) for key, val in obj.items()}
    elif isinstance(obj, Decimal):
        # Convert to int if it's a whole number, else float
        if obj % 1 == 0:
            return int(obj)
        return float(obj)
    return obj

def login_required(f):
    """Decorator for routes that require authentication"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'username' not in session:
            flash('Please log in to access this page.', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def is_admin(username):
    """Check if user is admin"""
    return username == ADMIN_USERNAME

def admin_required(f):
    """Decorator for admin-only routes"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'username' not in session:
            flash('Please log in to access this page.', 'error')
            return redirect(url_for('login'))
        if session.get('username') != ADMIN_USERNAME:
            flash('Admin access required.', 'error')
            return redirect(url_for('dashboard'))
        return f(*args, **kwargs)
    return decorated_function

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/dashboard')
@login_required
def dashboard():
    try:
        username = session['username']
        user = aws_service.get_user(username)
        portfolio = aws_service.get_portfolio(username)
        transactions = convert_decimals(aws_service.get_transactions(username))
        print(f"Dashboard - Portfolio for {username}: {portfolio}")

        # Calculate portfolio value
        portfolio_value = Decimal('0')
        portfolio_details = []
        for symbol, data in portfolio.items():
            try:
                if symbol in STOCK_DATABASE:
                    current_price = Decimal(str(STOCK_DATABASE[symbol]['price']))
                    quantity = int(data.get('quantity', 0))
                    avg_price = Decimal(str(data.get('avg_price', 0)))
                    
                    if quantity <= 0:
                        continue
                    
                    value = quantity * current_price
                    pnl = (current_price - avg_price) * quantity
                    portfolio_value += value
                    portfolio_details.append({
                        'symbol': symbol,
                        'name': STOCK_DATABASE[symbol]['name'],
                        'quantity': quantity,
                        'avg_price': float(avg_price),
                        'current_price': float(current_price),
                        'value': float(value),
                        'pnl': float(pnl)
                    })
            except Exception as symbol_error:
                print(f"Error processing symbol {symbol} in dashboard: {str(symbol_error)}")
                continue

        # Ensure balance is Decimal for calculation
        balance = user['balance'] if user and isinstance(user['balance'], Decimal) else Decimal(str(user['balance'] if user else 0))
        total_value = balance + portfolio_value

        return render_template('dashboard.html',
                             username=username,
                             user=user,
                             balance=float(balance),
                             portfolio=portfolio_details,
                             portfolio_value=float(portfolio_value),
                             total_value=float(total_value),
                             transactions=transactions[-10:],  # Last 10 transactions
                             stocks=STOCK_DATABASE)
    except Exception as e:
        print(f"Dashboard error: {str(e)}")
        import traceback
        traceback.print_exc()
        flash(f'Error loading dashboard: {str(e)}', 'error')
        return redirect(url_for('home'))

@app.route('/trade')
@login_required
def trade():
    return render_template('trade.html', stocks=STOCK_DATABASE)

@app.route('/api/buy', methods=['POST'])
@login_required
def buy_stock():
    try:
        username = session['username']
        data = request.get_json()
        symbol = data.get('symbol')
        quantity = int(data.get('quantity', 0))

        if not symbol or quantity <= 0:
            return jsonify({'success': False, 'error': 'Invalid data'})

        if symbol not in STOCK_DATABASE:
            return jsonify({'success': False, 'error': 'Stock not found'})

        user = aws_service.get_user(username)
        if not user:
            return jsonify({'success': False, 'error': 'User not found'})

        price = Decimal(str(STOCK_DATABASE[symbol]['price']))
        total_cost = price * quantity

        if user['balance'] < total_cost:
            return jsonify({'success': False, 'error': 'Insufficient balance'})

        # Update user balance
        new_balance = user['balance'] - total_cost
        aws_service.users_table.update_item(
            Key={'username': username},
            UpdateExpression='SET balance = :val',
            ExpressionAttributeValues={':val': new_balance}
        )

        # Update portfolio
        portfolio = aws_service.get_portfolio(username)
        if symbol in portfolio:
            current_qty = portfolio[symbol]['quantity']
            current_avg = portfolio[symbol]['avg_price']
            new_qty = current_qty + quantity
            new_avg = ((current_avg * current_qty) + (price * quantity)) / new_qty
            aws_service.update_portfolio(username, symbol, new_qty, new_avg)
        else:
            aws_service.update_portfolio(username, symbol, quantity, price)

        # Add transaction
        aws_service.add_transaction(username, 'BUY', symbol, quantity, price)

        # Send notification
        aws_service.send_notification(
            username,
            'Stock Purchase',
            f"Bought {quantity} shares of {symbol} at ${price:.2f} each. Total: ${total_cost:.2f}"
        )

        return jsonify({'success': True, 'message': f'Successfully bought {quantity} shares of {symbol}'})
    
    except Exception as e:
        print(f"Buy error: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': f'Error: {str(e)}'})

@app.route('/api/sell', methods=['POST'])
@login_required
def sell_stock():
    try:
        username = session['username']
        data = request.get_json()
        symbol = data.get('symbol')
        quantity = int(data.get('quantity', 0))

        if not symbol or quantity <= 0:
            return jsonify({'success': False, 'error': 'Invalid data'})

        portfolio = aws_service.get_portfolio(username)
        if symbol not in portfolio or portfolio[symbol]['quantity'] < quantity:
            return jsonify({'success': False, 'error': 'Insufficient shares'})

        price = Decimal(str(STOCK_DATABASE[symbol]['price']))
        total_value = price * quantity

        # Update portfolio
        current_qty = portfolio[symbol]['quantity']
        if current_qty == quantity:
            # Remove from portfolio
            aws_service.portfolios_table.delete_item(
                Key={'username': username, 'symbol': symbol}
            )
        else:
            aws_service.update_portfolio(username, symbol, current_qty - quantity, portfolio[symbol]['avg_price'])

        # Update user balance
        user = aws_service.get_user(username)
        new_balance = user['balance'] + total_value
        aws_service.users_table.update_item(
            Key={'username': username},
            UpdateExpression='SET balance = :val',
            ExpressionAttributeValues={':val': new_balance}
        )

        # Add transaction
        aws_service.add_transaction(username, 'SELL', symbol, quantity, price)

        # Send notification
        aws_service.send_notification(
            username,
            'Stock Sale',
            f"Sold {quantity} shares of {symbol} at ${price:.2f} each. Total: ${total_value:.2f}"
        )

        return jsonify({'success': True, 'message': f'Successfully sold {quantity} shares of {symbol}'})
    
    except Exception as e:
        print(f"Sell error: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'error': f'Error: {str(e)}'})

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        try:
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()

            if not username or not password:
                flash('Please fill in all fields', 'error')
                return render_template('login.html')

            # Check admin login
            if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
                session['username'] = username
                flash('Admin login successful!', 'success')
                return redirect(url_for('admin_dashboard'))

            # Check user login
            user = aws_service.get_user(username)
            if user and user['password'] == password:
                session['username'] = username
                flash('Login successful!', 'success')
                return redirect(url_for('dashboard'))
            else:
                flash('Invalid credentials', 'error')

        except Exception as e:
            print(f"Login error: {e}")
            flash('An error occurred during login', 'error')

    return render_template('login.html')

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        try:
            username = request.form.get('username', '').strip()
            password = request.form.get('password', '').strip()
            confirm_password = request.form.get('confirm_password', '').strip()

            if not all([username, password, confirm_password]):
                flash('Please fill in all fields', 'error')
                return render_template('signup.html')

            # Validate password confirmation
            if password != confirm_password:
                flash('Passwords do not match', 'error')
                return render_template('signup.html')

            if aws_service.get_user(username):
                flash('Username already exists', 'error')
                print(f"Signup error: Username {username} already exists")
            else:
                print(f"Attempting to create user: {username}")
                if aws_service.create_user(username, password):
                    print(f"User {username} created successfully")
                    aws_service.send_notification(
                        username,
                        'Account Created',
                        f"Welcome to Stock Trading Platform! Your account has been created successfully."
                    )
                    flash('Account created successfully! Please login.', 'success')
                    return redirect(url_for('login'))
                else:
                    print(f"Failed to create user: {username}")
                    flash('Error creating account', 'error')

        except Exception as e:
            print(f"Signup exception: {str(e)}")
            import traceback
            traceback.print_exc()
            flash('An error occurred during signup', 'error')

    return render_template('signup.html')

@app.route('/logout')
def logout():
    session.pop('username', None)
    flash('Logged out successfully', 'success')
    return redirect(url_for('home'))

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']

        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session['username'] = username
            return redirect(url_for('admin_dashboard'))
        else:
            flash('Invalid admin credentials', 'error')

    return render_template('admin_login.html')

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    # Get all users
    try:
        response = aws_service.users_table.scan()
        users = convert_decimals(response.get('Items', []))
    except Exception as e:
        print(f"Error scanning users: {str(e)}")
        import traceback
        traceback.print_exc()
        users = []

    # Get all transactions
    try:
        response = aws_service.transactions_table.scan()
        transactions = convert_decimals(response.get('Items', []))
        transactions.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
    except Exception as e:
        print(f"Error scanning transactions: {str(e)}")
        import traceback
        traceback.print_exc()
        transactions = []

    # Calculate stats
    total_users = len(users)
    total_balance = sum(user.get('balance', 0) for user in users)
    total_transactions = len(transactions)

    # Enrich user data with portfolio and transaction info
    enriched_users = []
    for user in users:
        username = user.get('username', '')
        try:
            portfolio = aws_service.get_portfolio(username)
            portfolio_value = Decimal('0')
            for symbol, data in portfolio.items():
                if symbol in STOCK_DATABASE:
                    current_price = Decimal(str(STOCK_DATABASE[symbol]['price']))
                    quantity = int(data.get('quantity', 0))
                    portfolio_value += quantity * current_price
            
            user_transactions = [t for t in transactions if t.get('username') == username]
            
            enriched_users.append({
                'username': username,
                'balance': user.get('balance', 0),
                'portfolio_value': float(portfolio_value),
                'total_value': user.get('balance', 0) + float(portfolio_value),
                'transactions_count': len(user_transactions),
                'created_at': user.get('created_at', 'N/A')
            })
        except Exception as e:
            print(f"Error enriching user {username}: {str(e)}")
            enriched_users.append({
                'username': username,
                'balance': user.get('balance', 0),
                'portfolio_value': 0,
                'total_value': user.get('balance', 0),
                'transactions_count': 0,
                'created_at': user.get('created_at', 'N/A')
            })

    return render_template('admin_dashboard.html',
                         users=enriched_users,
                         total_users=total_users,
                         total_balance=float(total_balance),
                         total_transactions=total_transactions,
                         transactions=transactions[:50])

@app.route('/admin/user/<username>')
@admin_required
def admin_view_user(username):
    try:
        user = convert_decimals(aws_service.get_user(username))
        if not user:
            flash('User not found', 'error')
            return redirect(url_for('admin_dashboard'))

        portfolio = aws_service.get_portfolio(username)
        all_transactions = aws_service.get_transactions(username)
        transactions = convert_decimals(all_transactions)
        print(f"Admin - Portfolio for {username}: {portfolio}")

        # Calculate portfolio details and value
        portfolio_details = []
        portfolio_value = Decimal('0')
        for symbol, data in portfolio.items():
            try:
                if symbol in STOCK_DATABASE:
                    current_price = Decimal(str(STOCK_DATABASE[symbol]['price']))
                    quantity = int(data.get('quantity', 0))
                    avg_price = Decimal(str(data.get('avg_price', 0)))
                    
                    if quantity <= 0:
                        continue
                    
                    value = quantity * current_price
                    portfolio_value += value
                    gain_loss = (current_price - avg_price) * quantity
                    portfolio_details.append({
                        'symbol': symbol,
                        'name': STOCK_DATABASE[symbol]['name'],
                        'shares': quantity,
                        'avg_price': float(avg_price),
                        'current_price': float(current_price),
                        'position_value': float(value),
                        'gain_loss': float(gain_loss)
                    })
            except Exception as symbol_error:
                print(f"Error processing symbol {symbol} in admin: {str(symbol_error)}")
                continue

        balance = user.get('balance', 0)
        total_value = balance + float(portfolio_value)

        return render_template('admin_user_detail.html',
                             username=username,
                             user_data=user,
                             user=user,
                             balance=balance,
                             portfolio=portfolio_details,
                             portfolio_value=float(portfolio_value),
                             total_value=total_value,
                             transactions=transactions)
    except Exception as e:
        print(f"Admin user detail error: {str(e)}")
        import traceback
        traceback.print_exc()
        flash(f'Error loading user details: {str(e)}', 'error')
        return redirect(url_for('admin_dashboard'))

@app.route('/admin/delete-user/<username>', methods=['POST'])
@admin_required
def delete_user(username):
    try:
        if username == ADMIN_USERNAME:
            return jsonify({'success': False, 'error': 'Cannot delete admin user'})
        
        # Delete user and all related data
        aws_service.users_table.delete_item(Key={'username': username})
        
        # Delete portfolio items
        portfolio = aws_service.get_portfolio(username)
        for symbol in portfolio.keys():
            aws_service.portfolios_table.delete_item(Key={'username': username, 'symbol': symbol})
        
        # Delete transactions
        transactions = aws_service.get_transactions(username)
        for trans in transactions:
            aws_service.transactions_table.delete_item(
                Key={'username': username, 'transaction_id': trans.get('transaction_id')}
            )
        
        print(f"User {username} deleted successfully")
        return jsonify({'success': True, 'message': f'User {username} deleted'})
    
    except Exception as e:
        print(f"Delete user error: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})



@app.route('/portfolio')
@login_required
def portfolio():
    try:
        username = session['username']
        portfolio = aws_service.get_portfolio(username)
        print(f"Portfolio data for {username}: {portfolio}")

        portfolio_details = []
        for symbol, data in portfolio.items():
            try:
                print(f"Processing symbol {symbol}: {data}")
                if symbol in STOCK_DATABASE:
                    current_price = Decimal(str(STOCK_DATABASE[symbol]['price']))
                    quantity = int(data.get('quantity', 0))
                    avg_price = Decimal(str(data.get('avg_price', 0)))
                    
                    if quantity <= 0:
                        continue
                    
                    position_value = quantity * current_price
                    gain_loss = (current_price - avg_price) * quantity
                    gain_loss_percent = ((current_price - avg_price) / avg_price * 100) if avg_price > 0 else 0
                    
                    portfolio_details.append({
                        'symbol': symbol,
                        'name': STOCK_DATABASE[symbol]['name'],
                        'shares': quantity,
                        'avg_price': float(avg_price),
                        'current_price': float(current_price),
                        'position_value': float(position_value),
                        'gain_loss': float(gain_loss),
                        'gain_loss_percent': float(gain_loss_percent)
                    })
                    print(f"✓ Added {symbol} to portfolio_details")
            except Exception as symbol_error:
                print(f"Error processing symbol {symbol}: {str(symbol_error)}")
                import traceback
                traceback.print_exc()
                continue

        print(f"Final portfolio_details: {portfolio_details}")
        return render_template('portfolio.html', portfolio=portfolio_details)
    except Exception as e:
        print(f"Portfolio error: {str(e)}")
        import traceback
        traceback.print_exc()
        flash(f'Error loading portfolio: {str(e)}', 'error')
        return redirect(url_for('dashboard'))

@app.route('/transactions')
@login_required
def transactions():
    username = session['username']
    transactions = aws_service.get_transactions(username)
    return render_template('transactions.html', transactions=transactions)

@app.route('/about')
def about():
    return render_template('about.html')

if __name__ == '__main__':
    print("Starting Stock Trading Platform...")
    print("AWS Region: us-east-1")
    print("SNS Topic: stock-trading-notifications")
    print("Running on http://0.0.0.0:5000")
    app.run(host='0.0.0.0', port=5000, debug=False)

if __name__ == '__main__':
    app.run(debug=True, port=5000)