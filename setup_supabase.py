from app import create_app, db
# Import ALL your models here so SQLAlchemy knows what tables to create
from app.models import User, Screen, ScreenGroup, Playlist, Media, PlaylistItem, Ticker

app = create_app()

def setup_database():
    with app.app_context():
        print("🚀 Connecting to Supabase...")
        
        # 1. Create all tables defined in your models
        try:
            db.create_all()
            print("✅ Database tables created successfully.")
        except Exception as e:
            print(f"❌ Error creating tables: {e}")
            return

        # 2. Create the Ticker (Required for the player to work)
        if not Ticker.query.first():
            default_ticker = Ticker(message="Welcome to SignageOS", is_active=True)
            db.session.add(default_ticker)
            print("✅ Default Ticker created.")

        # 3. Create Super Admin User
        admin_username = "admin"
        admin_password = "admin123"  # <--- CHANGE THIS IF YOU WANT
        
        existing_user = User.query.filter_by(username=admin_username).first()
        
        if not existing_user:
            admin = User(username=admin_username, role='super_admin')
            admin.set_password(admin_password)
            db.session.add(admin)
            db.session.commit()
            print(f"✅ Admin user created successfully!")
            print(f"👉 Login with: {admin_username} / {admin_password}")
        else:
            print("ℹ️ Admin user already exists. Skipping creation.")
            
        print("\n🎉 Setup Complete! You can now run 'python run.py'")

if __name__ == '__main__':
    setup_database()