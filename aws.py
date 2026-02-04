import boto3
from botocore.exceptions import ClientError
from datetime import datetime
from decimal import Decimal
import os

class AWSService:
    def __init__(self):
        # AWS Configuration
        self.region = 'us-east-1'
        self.topic_arn = 'arn:aws:sns:us-east-1:127214193246:stock_trading_notification'

        # Initialize AWS services
        try:
            self.dynamodb = boto3.resource('dynamodb', region_name=self.region)
            self.sns = boto3.client('sns', region_name=self.region)

            # Connect to DynamoDB tables
            self.users_table = self.dynamodb.Table('StockTradingUsers')
            self.portfolios_table = self.dynamodb.Table('StockTradingPortfolios')
            self.transactions_table = self.dynamodb.Table('StockTradingTransactions')
            self.admin_settings_table = self.dynamodb.Table('StockTradingAdminSettings')

            print("✓ AWS services initialized successfully")

        except Exception as e:
            print(f"✗ AWS initialization failed: {e}")
            raise

    def send_notification(self, username, subject, message):
        """Send SNS email notification"""
        try:
            full_message = (
                f"User: {username}\n"
                f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"\n{message}"
            )
            self.sns.publish(
                TopicArn=self.topic_arn,
                Subject=f"[Stock Trading] {subject}",
                Message=full_message
            )
            print(f"✓ Notification sent: {subject}")
        except ClientError as e:
            print(f"✗ SNS error: {e}")
        except Exception as e:
            print(f"✗ Notification failed: {e}")

    def get_user(self, username):
        """Get user from DynamoDB"""
        try:
            response = self.users_table.get_item(Key={'username': username})
            return response.get('Item')
        except Exception as e:
            print(f"✗ Error getting user {username}: {e}")
            return None

    def create_user(self, username, password):
        """Create new user in DynamoDB"""
        try:
            print(f"Creating user: {username}")
            self.users_table.put_item(Item={
                'username': username,
                'password': password,
                'created_at': datetime.now().isoformat(),
                'balance': Decimal('10000.00')
            })
            print(f"✓ User created successfully: {username}")
            return True
        except Exception as e:
            print(f"✗ Error creating user {username}: {str(e)}")
            import traceback
            traceback.print_exc()
            return False

    def get_portfolio(self, username):
        """Get user portfolio from DynamoDB"""
        try:
            response = self.portfolios_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key('username').eq(username)
            )
            portfolio = {}
            for item in response.get('Items', []):
                portfolio[item['symbol']] = {
                    'quantity': item['quantity'],
                    'avg_price': item['avg_price']
                }
            return portfolio
        except Exception as e:
            print(f"✗ Error getting portfolio for {username}: {e}")
            return {}

    def update_portfolio(self, username, symbol, quantity, price):
        """Update user portfolio in DynamoDB"""
        try:
            self.portfolios_table.put_item(Item={
                'username': username,
                'symbol': symbol,
                'quantity': quantity,
                'avg_price': price
            })
            return True
        except Exception as e:
            print(f"✗ Error updating portfolio for {username}: {e}")
            return False

    def add_transaction(self, username, transaction_type, symbol, quantity, price):
        """Add transaction to DynamoDB"""
        try:
            transaction_id = f"{username}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{symbol}"
            self.transactions_table.put_item(Item={
                'username': username,
                'transaction_id': transaction_id,
                'type': transaction_type,
                'symbol': symbol,
                'quantity': quantity,
                'price': price,
                'total': price * quantity,
                'timestamp': datetime.now().isoformat()
            })
            return True
        except Exception as e:
            print(f"✗ Error adding transaction for {username}: {e}")
            return False

    def get_transactions(self, username):
        """Get user transactions from DynamoDB"""
        try:
            response = self.transactions_table.query(
                KeyConditionExpression=boto3.dynamodb.conditions.Key('username').eq(username)
            )
            return response.get('Items', [])
        except Exception as e:
            print(f"✗ Error getting transactions for {username}: {e}")
            return []

# Global AWS service instance

aws_service = AWSService()

