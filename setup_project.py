import os

def create_structure():
    # Define the project structure
    structure = {
        'root': [
            'run.py',
            'config.py',
            'requirements.txt'
        ],
        'app': [
            '__init__.py',
            'models.py',
            'sockets.py',
            'utils.py'
        ],
        'app/auth': [
            '__init__.py',
            'routes.py'
        ],
        'app/main': [
            '__init__.py',
            'routes.py'
        ],
        'app/static/css': [],
        'app/static/js': ['player.js', 'sw.js'],
        'app/static/uploads': [],
        'app/templates': ['base.html', 'player.html'],
        'app/templates/auth': ['login.html'],
        'app/templates/dashboard': [
            'index.html', 
            'moderation.html', 
            'playlist.html', 
            'library.html'
        ]
    }

    base_dir = os.getcwd()
    print(f"🚀 Creating project structure in: {base_dir}\n")

    for folder, files in structure.items():
        # Create Directory
        # Handle 'root' specifically to stay in base_dir, others go into subfolders
        target_dir = base_dir if folder == 'root' else os.path.join(base_dir, folder)
        
        if folder != 'root':
            os.makedirs(target_dir, exist_ok=True)
            print(f"📁 Created Directory: {folder}")

        # Create Files
        for filename in files:
            file_path = os.path.join(target_dir, filename)
            if not os.path.exists(file_path):
                with open(file_path, 'w') as f:
                    pass # Create empty file
                print(f"   📄 Created File: {filename}")
            else:
                print(f"   ⚠️  Skipped (Exists): {filename}")

    print("\n✅ Project structure setup complete!")
    print("Next Step: I will provide the code for 'config.py' and 'requirements.txt'.")

if __name__ == "__main__":
    create_structure()