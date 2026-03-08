# Enterprise Signage System (SignageOS)

**SignageOS** is an enterprise-grade web application designed to manage fleets of digital signage screens. It provides a centralized dashboard for administrators to upload media, create scheduled playlists, and deploy complex layouts to remote screens. The system utilizes WebSockets for real-time synchronization and Service Workers for offline playback reliability.

## 🚀 Key Features

### 📺 Fleet Management
* **Real-time Monitoring:** Dashboard view of online/offline status for all registered screens.
* **Screen Grouping:** Organize screens into groups to apply shared settings and content simultaneously.
* **Remote Control:** Force refresh, assign playlists, or trigger emergency broadcasts instantly.

### 🎨 Visual Layout Designer
* **Multi-Zone Support:** Create custom screen layouts with multiple content zones (e.g., main video area + sidebars).
* **Drag-and-Drop Editor:** Visual interface to resize and position zones, supporting both Landscape (16:9) and Portrait (9:16) orientations.
* **Inheritance:** Screens can inherit layouts from their assigned groups.

### 📅 Advanced Scheduling & Playlists
* **Content Scheduling:** Schedule items by specific date ranges, time of day, and days of the week.
* **Media Support:** Supports Images, Videos (MP4), YouTube links, and Web pages (IFrames).
* **Drag-and-Drop Builder:** Easily reorder playlist items using a visual interface.

### 🛡️ Enterprise Security & Roles
* **Role-Based Access Control (RBAC):** Distinct roles for Super Admins, Department Admins, and Uploaders.
* **Department Isolation:** Users and content can be segregated by department.
* **Content Moderation:** Uploaded content enters a "pending" queue for admin approval before going live.

### 📊 Interactive Features
* **Survey Builder:** Create custom surveys with QR code integration for audience engagement.
* **Live Ticker:** Global scrolling text ticker for announcements.
* **Emergency Override:** One-click emergency broadcast mode that takes over all screens.

## 🛠️ Tech Stack

* **Backend:** Python, Flask, SQLAlchemy
* **Real-time Communication:** Flask-SocketIO
* **Frontend:** HTML5, Bootstrap 5, JavaScript (Vanilla)
* **Player Engine:** Web-based player with Service Worker caching for offline resilience.

## 🔧 Installation

**1. Clone the repository**
```bash
git clone [https://github.com/yourusername/signage-os.git](https://github.com/yourusername/signage-os.git)
cd signage-os
```

**2. Create a virtual environment**
```bash
# Linux/macOS
python3 -m venv venv
source venv/bin/activate

# Windows
python -m venv venv
venv\Scripts\activate
```

**3. Install dependencies**
```bash
pip install -r requirements.txt
```

**4. Run the application**
```bash
python run.py
```
The server will start at http://0.0.0.0:5000.


Default Credentials
The database will seed a default super admin user on the first run:
```bash
Username: admin
Password: admin
```
