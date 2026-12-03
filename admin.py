import os
from datetime import datetime
from functools import wraps
from zoneinfo import ZoneInfo

from bson import ObjectId
from dotenv import load_dotenv
from flask import (
    Flask,
    flash,
    redirect,
    render_template_string,
    request,
    session,
    url_for,
)
from pymongo import MongoClient

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET", "change_this_secret_key")

TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Dhaka"))
MONGO_URI = os.getenv("MONGO_URI", "mongodb://localhost:27017")
MONGO_DB_NAME = os.getenv("MONGO_DB_NAME", "telegram_video_bot")

ADMIN_USER = os.getenv("ADMIN_USER", "admin")
ADMIN_PASS = os.getenv("ADMIN_PASS", "admin123")
ADMIN_PORT = int(os.getenv("ADMIN_PORT", "5000"))

client = MongoClient(MONGO_URI)
db = client[MONGO_DB_NAME]

users_col = db["users"]
videos_col = db["videos"]
tasks_col = db["tasks"]
sent_videos_col = db["sent_videos"]
settings_col = db["settings"]
logs_col = db["activity_logs"]


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logged_in"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def get_settings():
    doc = settings_col.find_one({"_id": "bot_config"})
    if not doc:
        doc = {
            "_id": "bot_config",
            "daily_free_credits": 1,
            "auto_delete_minutes": 20,
            "updated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
        }
        settings_col.insert_one(doc)
    return doc


# ==========================================
# HTML TEMPLATES (SIDEBAR + TABS + EDIT MODAL)
# ==========================================

LOGIN_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Bot Admin Login</title>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-950 text-slate-100 min-h-screen flex items-center justify-center p-4">
  <div class="w-full max-w-sm bg-slate-900 border border-slate-800 rounded-2xl p-6 shadow-2xl">
    <div class="text-center mb-6">
      <div class="inline-flex items-center justify-center w-12 h-12 rounded-xl bg-indigo-600/20 text-indigo-400 text-xl font-bold mb-3">⚡</div>
      <h1 class="text-xl font-bold">VideoBot Admin</h1>
      <p class="text-xs text-slate-400 mt-1">Standalone MongoDB Control Panel</p>
    </div>
    {% with messages = get_flashed_messages() %}
      {% if messages %}
        <div class="bg-rose-500/20 border border-rose-500 text-rose-200 text-xs px-3 py-2.5 rounded-lg mb-4">
          {{ messages[0] }}
        </div>
      {% endif %}
    {% endwith %}
    <form method="POST" class="space-y-4">
      <div>
        <label class="block text-xs text-slate-400 mb-1">Username</label>
        <input type="text" name="username" required class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-indigo-500">
      </div>
      <div>
        <label class="block text-xs text-slate-400 mb-1">Password</label>
        <input type="password" name="password" required class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-sm focus:outline-none focus:border-indigo-500">
      </div>
      <button type="submit" class="w-full bg-indigo-600 hover:bg-indigo-500 font-medium py-2.5 rounded-lg text-sm transition">
        Sign In
      </button>
    </form>
  </div>
</body>
</html>
"""

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>VideoBot Admin Panel</title>
  <script src="https://cdn.tailwindcss.com"></script>
</head>
<body class="bg-slate-950 text-slate-100 min-h-screen flex flex-col md:flex-row">

  <!-- MOBILE TOP HEADER -->
  <header class="md:hidden bg-slate-900 border-b border-slate-800 px-4 py-3 flex items-center justify-between sticky top-0 z-30">
    <div class="flex items-center gap-2">
      <span class="text-indigo-400 font-bold text-base">⚡ VideoBot Admin</span>
    </div>
    <button onclick="toggleSidebar()" class="bg-slate-800 hover:bg-slate-700 px-3 py-1.5 rounded-lg text-xs font-medium">
      ☰ Menu
    </button>
  </header>

  <!-- SIDEBAR -->
  <aside id="sidebar" class="fixed inset-y-0 left-0 z-40 w-64 bg-slate-900 border-r border-slate-800 transform -translate-x-full md:translate-x-0 md:static transition-transform duration-200 flex flex-col justify-between">
    <div>
      <div class="p-5 border-b border-slate-800">
        <div class="flex items-center justify-between">
          <span class="text-indigo-400 font-bold text-lg">⚡ VideoBot Admin</span>
          <button onclick="toggleSidebar()" class="md:hidden text-slate-400 hover:text-white text-sm">✕</button>
        </div>
        <p class="text-xs text-slate-500 mt-1 truncate">DB: {{ db_name }}</p>
      </div>

      <nav class="p-3 space-y-1.5 text-sm">
        <button onclick="switchTab('overview')" id="nav-overview"
                class="nav-btn w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-left transition">
          <span>📊</span> <span>Overview & Actions</span>
        </button>
        <button onclick="switchTab('users')" id="nav-users"
                class="nav-btn w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-left transition">
          <span class="flex items-center gap-3"><span>👥</span> <span>Users</span></span>
          <span class="text-xs bg-slate-800 px-2 py-0.5 rounded-full text-slate-300">{{ stats.total_users }}</span>
        </button>
        <button onclick="switchTab('tasks')" id="nav-tasks"
                class="nav-btn w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-left transition">
          <span class="flex items-center gap-3"><span>📢</span> <span>Tasks</span></span>
          <span class="text-xs bg-slate-800 px-2 py-0.5 rounded-full text-emerald-400">{{ stats.active_tasks }}</span>
        </button>
        <button onclick="switchTab('videos')" id="nav-videos"
                class="nav-btn w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl text-left transition">
          <span class="flex items-center gap-3"><span>🎬</span> <span>Videos</span></span>
          <span class="text-xs bg-slate-800 px-2 py-0.5 rounded-full text-indigo-400">{{ stats.total_videos }}</span>
        </button>
        <button onclick="switchTab('settings')" id="nav-settings"
                class="nav-btn w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-left transition">
          <span>⚙️</span> <span>Bot Settings</span>
        </button>
      </nav>
    </div>

    <div class="p-4 border-t border-slate-800">
      <div class="bg-slate-800/60 rounded-xl p-3 mb-3 text-xs space-y-1">
        <div class="flex justify-between text-slate-400">
          <span>Daily Free:</span>
          <span class="text-slate-200 font-semibold">{{ settings.daily_free_credits }} Video(s)</span>
        </div>
        <div class="flex justify-between text-slate-400">
          <span>Auto-Delete:</span>
          <span class="text-slate-200 font-semibold">{{ settings.auto_delete_minutes }} Min</span>
        </div>
      </div>
      <a href="{{ url_for('logout') }}" class="block w-full text-center bg-rose-600/80 hover:bg-rose-600 py-2 rounded-xl text-xs font-medium transition">
        Logout
      </a>
    </div>
  </aside>

  <!-- MAIN CONTENT AREA -->
  <main class="flex-1 p-4 md:p-7 max-w-7xl w-full mx-auto space-y-6">
    {% with messages = get_flashed_messages() %}
      {% if messages %}
        <div class="bg-emerald-500/15 border border-emerald-500/50 text-emerald-200 text-sm px-4 py-3 rounded-xl flex items-center justify-between">
          <span>{{ messages[0] }}</span>
          <button onclick="this.parentElement.remove()" class="text-emerald-300 hover:text-white text-xs">✕</button>
        </div>
      {% endif %}
    {% endwith %}

    <!-- TOP STATS BAR -->
    <div class="grid grid-cols-2 lg:grid-cols-4 gap-4">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4">
        <p class="text-xs text-slate-400">Total Users</p>
        <p class="text-2xl font-bold mt-1">{{ stats.total_users }}</p>
      </div>
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4">
        <p class="text-xs text-slate-400">Video Library</p>
        <p class="text-2xl font-bold mt-1 text-indigo-400">{{ stats.total_videos }}</p>
      </div>
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4">
        <p class="text-xs text-slate-400">Active Tasks</p>
        <p class="text-2xl font-bold mt-1 text-emerald-400">{{ stats.active_tasks }}</p>
      </div>
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4">
        <p class="text-xs text-slate-400">Pending Auto-Deletes</p>
        <p class="text-2xl font-bold mt-1 text-amber-400">{{ stats.pending_deletes }}</p>
      </div>
    </div>

    <!-- ========================================== -->
    <!-- TAB 1: OVERVIEW & USER ACTIONS -->
    <!-- ========================================== -->
    <section id="tab-overview" class="tab-panel space-y-6">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-5">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-4">
          <div>
            <h2 class="text-base font-semibold">📊 Live User Actions</h2>
            <p class="text-xs text-slate-400">Real-time feed of user activity across Private Chats and Groups (latest 50).</p>
          </div>
          <div class="flex gap-2">
            <a href="{{ url_for('dashboard', tab='overview') }}" class="text-xs bg-slate-800 hover:bg-slate-700 px-3 py-1.5 rounded-lg transition">
              ↻ Refresh
            </a>
            <form method="POST" action="{{ url_for('clear_logs') }}">
              <button type="submit" class="text-xs bg-rose-600/20 hover:bg-rose-600/80 text-rose-300 hover:text-white px-3 py-1.5 rounded-lg transition">
                Clear Logs
              </button>
            </form>
          </div>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs sm:text-sm">
            <thead class="text-slate-400 border-b border-slate-800">
              <tr>
                <th class="py-2.5 pr-3">Time</th>
                <th class="py-2.5 pr-3">User</th>
                <th class="py-2.5 pr-3">Source</th>
                <th class="py-2.5 pr-3">Action</th>
                <th class="py-2.5">Details</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-800/70">
              {% for log in logs %}
              <tr class="hover:bg-slate-800/30">
                <td class="py-2.5 pr-3 text-slate-400 whitespace-nowrap text-xs">{{ log.created_at }}</td>
                <td class="py-2.5 pr-3 font-medium">
                  {{ log.full_name or 'User' }}
                  <span class="text-slate-400 text-xs block">{{ '@' + log.username if log.username else log.user_id }}</span>
                </td>
                <td class="py-2.5 pr-3">
                  <span class="px-2 py-0.5 rounded text-xs {{ 'bg-purple-500/20 text-purple-300' if log.chat_type == 'group' else 'bg-sky-500/20 text-sky-300' }}">
                    {{ log.chat_type }}
                  </span>
                </td>
                <td class="py-2.5 pr-3 font-mono text-xs text-emerald-300">{{ log.action }}</td>
                <td class="py-2.5 text-slate-300 text-xs">{{ log.details }}</td>
              </tr>
              {% else %}
              <tr><td colspan="5" class="py-6 text-center text-slate-500">No user actions recorded yet.</td></tr>
              {% endfor %}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- ========================================== -->
    <!-- TAB 2: USERS MANAGEMENT -->
    <!-- ========================================== -->
    <section id="tab-users" class="tab-panel hidden space-y-6">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-5">
        <div class="flex flex-wrap items-center justify-between gap-2 mb-4">
          <div>
            <h2 class="text-base font-semibold">👥 Registered Users</h2>
            <p class="text-xs text-slate-400">Manage credits, reset daily tasks, or clear watched history.</p>
          </div>
          <form method="GET" class="flex gap-2">
            <input type="hidden" name="tab" value="users">
            <input type="text" name="q" value="{{ search_q }}" placeholder="Search user_id or name..."
                   class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-1.5 text-xs focus:outline-none focus:border-indigo-500">
            <button type="submit" class="bg-indigo-600 hover:bg-indigo-500 px-3 py-1.5 rounded-lg text-xs font-medium">Search</button>
          </form>
        </div>
        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs sm:text-sm">
            <thead class="text-slate-400 border-b border-slate-800">
              <tr>
                <th class="py-2.5 pr-3">User ID</th>
                <th class="py-2.5 pr-3">Name / Username</th>
                <th class="py-2.5 pr-3">Credits</th>
                <th class="py-2.5 pr-3">Watched</th>
                <th class="py-2.5 pr-3">Tasks Done</th>
                <th class="py-2.5 pr-3">Last Reset</th>
                <th class="py-2.5">Actions</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-800/70">
              {% for u in users %}
              <tr class="hover:bg-slate-800/30">
                <td class="py-2.5 pr-3 font-mono text-xs">{{ u.user_id }}</td>
                <td class="py-2.5 pr-3">
                  {{ u.full_name or 'N/A' }}
                  {% if u.username %}<span class="text-slate-400 text-xs block">@{{ u.username }}</span>{% endif %}
                </td>
                <td class="py-2.5 pr-3 font-bold text-indigo-400">{{ u.credits or 0 }}</td>
                <td class="py-2.5 pr-3">{{ (u.watched_videos or [])|length }}</td>
                <td class="py-2.5 pr-3">{{ (u.completed_tasks or [])|length }}</td>
                <td class="py-2.5 pr-3 text-slate-400 text-xs">{{ u.last_reset_date or '-' }}</td>
                <td class="py-2.5">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <form method="POST" action="{{ url_for('user_action') }}" class="inline">
                      <input type="hidden" name="user_id" value="{{ u.user_id }}">
                      <input type="hidden" name="op" value="add_credit">
                      <button class="bg-emerald-600/80 hover:bg-emerald-600 px-2.5 py-1 rounded text-xs">+1 Credit</button>
                    </form>
                    <form method="POST" action="{{ url_for('user_action') }}" class="inline">
                      <input type="hidden" name="user_id" value="{{ u.user_id }}">
                      <input type="hidden" name="op" value="reset_today">
                      <button class="bg-amber-600/80 hover:bg-amber-600 px-2.5 py-1 rounded text-xs">Reset Daily</button>
                    </form>
                    <form method="POST" action="{{ url_for('user_action') }}" class="inline">
                      <input type="hidden" name="user_id" value="{{ u.user_id }}">
                      <input type="hidden" name="op" value="clear_watched">
                      <button class="bg-slate-700 hover:bg-slate-600 px-2.5 py-1 rounded text-xs">Clear Watched</button>
                    </form>
                  </div>
                </td>
              </tr>
              {% else %}
              <tr><td colspan="7" class="py-6 text-center text-slate-500">No users found.</td></tr>
              {% endfor %}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- ========================================== -->
    <!-- TAB 3: TASKS MANAGEMENT (ADD + EDIT + TOGGLE + DELETE) -->
    <!-- ========================================== -->
    <section id="tab-tasks" class="tab-panel hidden space-y-6">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-5">
        <h2 class="text-base font-semibold mb-1">📢 Channel / Group Join Tasks</h2>
        <p class="text-xs text-slate-400 mb-4">Add new tasks or click <b>Edit</b> on any task to modify title, link, chat ID, bonus credits, or order.</p>

        <!-- ADD NEW TASK FORM -->
        <form method="POST" action="{{ url_for('add_task') }}" class="grid grid-cols-1 sm:grid-cols-7 gap-2 mb-6 bg-slate-800/40 p-3 rounded-xl border border-slate-800">
          <select name="type" class="bg-slate-800 border border-slate-700 rounded-lg px-2.5 py-2 text-xs">
            <option value="channel">Channel</option>
            <option value="group">Group</option>
          </select>
          <input type="text" name="title" placeholder="Title (e.g. Join now)" required class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          <input type="text" name="chat_id" placeholder="@username or -100..." required class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          <input type="url" name="url" placeholder="https://t.me/..." required class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs sm:col-span-2">
          <input type="number" name="bonus_videos" value="1" min="1" placeholder="Bonus" required class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          <button type="submit" class="bg-indigo-600 hover:bg-indigo-500 rounded-lg text-xs font-medium py-2">+ Add Task</button>
        </form>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs sm:text-sm">
            <thead class="text-slate-400 border-b border-slate-800">
              <tr>
                <th class="py-2.5 pr-3">Order</th>
                <th class="py-2.5 pr-3">Type</th>
                <th class="py-2.5 pr-3">Title & Link</th>
                <th class="py-2.5 pr-3">Chat ID</th>
                <th class="py-2.5 pr-3">Bonus</th>
                <th class="py-2.5 pr-3">Status</th>
                <th class="py-2.5">Actions</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-800/70">
              {% for t in tasks %}
              <tr class="hover:bg-slate-800/30">
                <td class="py-2.5 pr-3 text-slate-400">{{ t.order or 1 }}</td>
                <td class="py-2.5 pr-3 capitalize">{{ t.type }}</td>
                <td class="py-2.5 pr-3">
                  <div class="font-medium">{{ t.title }}</div>
                  <a href="{{ t.url }}" target="_blank" class="text-indigo-400 text-xs hover:underline truncate block max-w-[200px]">{{ t.url }}</a>
                </td>
                <td class="py-2.5 pr-3 font-mono text-xs">{{ t.chat_id }}</td>
                <td class="py-2.5 pr-3 font-semibold text-emerald-400">+{{ t.bonus_videos }}</td>
                <td class="py-2.5 pr-3">
                  <span class="px-2 py-0.5 rounded text-xs {{ 'bg-emerald-500/20 text-emerald-300' if t.enabled == 1 else 'bg-slate-700 text-slate-400' }}">
                    {{ 'Enabled' if t.enabled == 1 else 'Disabled' }}
                  </span>
                </td>
                <td class="py-2.5">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <button type="button"
                            data-id="{{ t._id }}"
                            data-type="{{ t.type }}"
                            data-title="{{ t.title }}"
                            data-chatid="{{ t.chat_id }}"
                            data-url="{{ t.url }}"
                            data-bonus="{{ t.bonus_videos }}"
                            data-order="{{ t.order or 1 }}"
                            data-enabled="{{ t.enabled }}"
                            onclick="openEditTaskModal(this)"
                            class="bg-indigo-600/80 hover:bg-indigo-600 px-2.5 py-1 rounded text-xs">
                      Edit
                    </button>
                    <form method="POST" action="{{ url_for('toggle_task', task_id=t._id) }}" class="inline">
                      <button class="bg-slate-800 hover:bg-slate-700 px-2.5 py-1 rounded text-xs">Toggle</button>
                    </form>
                    <form method="POST" action="{{ url_for('delete_task', task_id=t._id) }}" class="inline" onsubmit="return confirm('Delete this task?');">
                      <button class="bg-rose-600/80 hover:bg-rose-600 px-2.5 py-1 rounded text-xs">Delete</button>
                    </form>
                  </div>
                </td>
              </tr>
              {% else %}
              <tr><td colspan="7" class="py-6 text-center text-slate-500">No tasks configured yet.</td></tr>
              {% endfor %}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- ========================================== -->
    <!-- TAB 4: VIDEOS MANAGEMENT -->
    <!-- ========================================== -->
    <section id="tab-videos" class="tab-panel hidden space-y-6">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-5">
        <h2 class="text-base font-semibold mb-1">🎬 Video Library</h2>
        <p class="text-xs text-slate-400 mb-4">Showing latest 50 videos stored in MongoDB.</p>

        <form method="POST" action="{{ url_for('add_video') }}" class="grid grid-cols-1 sm:grid-cols-4 gap-2 mb-6 bg-slate-800/40 p-3 rounded-xl border border-slate-800">
          <input type="number" name="channel_id" placeholder="Channel ID (-100...)" required class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          <input type="number" name="message_id" placeholder="Message ID (e.g. 36)" required class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          <input type="text" name="category" value="vid65" placeholder="Category" class="bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          <button type="submit" class="bg-indigo-600 hover:bg-indigo-500 rounded-lg text-xs font-medium py-2">+ Add Video</button>
        </form>

        <div class="overflow-x-auto">
          <table class="w-full text-left text-xs sm:text-sm">
            <thead class="text-slate-400 border-b border-slate-800">
              <tr>
                <th class="py-2.5 pr-3">Channel ID</th>
                <th class="py-2.5 pr-3">Message ID</th>
                <th class="py-2.5 pr-3">Category</th>
                <th class="py-2.5 pr-3">Cached File ID</th>
                <th class="py-2.5">Action</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-800/70">
              {% for v in videos %}
              <tr class="hover:bg-slate-800/30">
                <td class="py-2.5 pr-3 font-mono text-xs">{{ v.channel_id }}</td>
                <td class="py-2.5 pr-3 font-bold">{{ v.message_id }}</td>
                <td class="py-2.5 pr-3 text-slate-400">{{ v.category or '-' }}</td>
                <td class="py-2.5 pr-3 text-xs {{ 'text-emerald-400' if v.file_id else 'text-slate-500' }}">
                  {{ 'Cached' if v.file_id else 'Not cached yet' }}
                </td>
                <td class="py-2.5">
                  <form method="POST" action="{{ url_for('delete_video', video_id=v._id) }}" onsubmit="return confirm('Delete this video?');">
                    <button class="bg-rose-600/80 hover:bg-rose-600 px-2.5 py-1 rounded text-xs">Delete</button>
                  </form>
                </td>
              </tr>
              {% else %}
              <tr><td colspan="5" class="py-6 text-center text-slate-500">No videos in library.</td></tr>
              {% endfor %}
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- ========================================== -->
    <!-- TAB 5: BOT SETTINGS -->
    <!-- ========================================== -->
    <section id="tab-settings" class="tab-panel hidden space-y-6">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-6 max-w-2xl">
        <div class="flex items-center justify-between mb-5">
          <div>
            <h2 class="text-base font-semibold">⚙️ Bot Global Settings (MongoDB Live)</h2>
            <p class="text-xs text-slate-400 mt-0.5">Changes apply immediately to both Private Chats and Groups.</p>
          </div>
          <span class="text-xs text-slate-500">Last updated: {{ settings.updated_at or 'N/A' }}</span>
        </div>

        <form method="POST" action="{{ url_for('update_settings') }}" class="space-y-4">
          <div>
            <label class="block text-xs text-slate-400 mb-1.5">Free Videos Per Day (Unlocks at 12:00 AM)</label>
            <input type="number" min="0" max="100" name="daily_free_credits" value="{{ settings.daily_free_credits }}" required
                   class="w-full bg-slate-800 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:border-indigo-500">
          </div>
          <div>
            <label class="block text-xs text-slate-400 mb-1.5">Auto-Delete Sent Videos After (Minutes)</label>
            <input type="number" min="1" max="1440" name="auto_delete_minutes" value="{{ settings.auto_delete_minutes }}" required
                   class="w-full bg-slate-800 border border-slate-700 rounded-xl px-3.5 py-2.5 text-sm focus:outline-none focus:border-indigo-500">
          </div>
          <div class="pt-2">
            <button type="submit" class="bg-indigo-600 hover:bg-indigo-500 font-medium py-2.5 px-6 rounded-xl text-sm transition">
              Save Settings
            </button>
          </div>
        </form>
      </div>
    </section>

  </main>

  <!-- ========================================== -->
  <!-- EDIT TASK MODAL -->
  <!-- ========================================== -->
  <div id="editTaskModal" class="fixed inset-0 z-50 hidden bg-black/70 backdrop-blur-sm flex items-center justify-center p-4">
    <div class="bg-slate-900 border border-slate-800 rounded-2xl w-full max-w-md p-6 shadow-2xl">
      <div class="flex items-center justify-between mb-4">
        <h3 class="text-base font-semibold">✏️ Edit Task</h3>
        <button onclick="closeEditTaskModal()" class="text-slate-400 hover:text-white text-sm">✕</button>
      </div>
      <form id="editTaskForm" method="POST" class="space-y-3.5 text-xs sm:text-sm">
        <div class="grid grid-cols-2 gap-3">
          <div>
            <label class="block text-xs text-slate-400 mb-1">Type</label>
            <select id="edit-type" name="type" class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
              <option value="channel">Channel</option>
              <option value="group">Group</option>
            </select>
          </div>
          <div>
            <label class="block text-xs text-slate-400 mb-1">Status</label>
            <select id="edit-enabled" name="enabled" class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
              <option value="1">Enabled</option>
              <option value="0">Disabled</option>
            </select>
          </div>
        </div>

        <div>
          <label class="block text-xs text-slate-400 mb-1">Button Title</label>
          <input type="text" id="edit-title" name="title" required class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
        </div>

        <div>
          <label class="block text-xs text-slate-400 mb-1">Chat ID (@username or -100...)</label>
          <input type="text" id="edit-chatid" name="chat_id" required class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
        </div>

        <div>
          <label class="block text-xs text-slate-400 mb-1">Invite / Join URL</label>
          <input type="url" id="edit-url" name="url" required class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
        </div>

        <div class="grid grid-cols-2 gap-3">
          <div>
            <label class="block text-xs text-slate-400 mb-1">Bonus Videos</label>
            <input type="number" id="edit-bonus" name="bonus_videos" min="1" required class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          </div>
          <div>
            <label class="block text-xs text-slate-400 mb-1">Sort Order</label>
            <input type="number" id="edit-order" name="order" min="1" required class="w-full bg-slate-800 border border-slate-700 rounded-lg px-3 py-2 text-xs">
          </div>
        </div>

        <div class="flex justify-end gap-2 pt-3">
          <button type="button" onclick="closeEditTaskModal()" class="bg-slate-800 hover:bg-slate-700 px-4 py-2 rounded-lg text-xs">
            Cancel
          </button>
          <button type="submit" class="bg-indigo-600 hover:bg-indigo-500 px-4 py-2 rounded-lg text-xs font-medium">
            Save Changes
          </button>
        </div>
      </form>
    </div>
  </div>

  <script>
    function toggleSidebar() {
      const sb = document.getElementById('sidebar');
      sb.classList.toggle('-translate-x-full');
    }

    function switchTab(tabName) {
      document.querySelectorAll('.tab-panel').forEach(el => el.classList.add('hidden'));
      document.querySelectorAll('.nav-btn').forEach(btn => {
        btn.classList.remove('bg-indigo-600', 'text-white', 'font-medium');
        btn.classList.add('text-slate-400', 'hover:bg-slate-800', 'hover:text-slate-100');
      });

      const targetPanel = document.getElementById('tab-' + tabName) || document.getElementById('tab-overview');
      const targetNav = document.getElementById('nav-' + tabName) || document.getElementById('nav-overview');

      targetPanel.classList.remove('hidden');
      targetNav.classList.remove('text-slate-400', 'hover:bg-slate-800', 'hover:text-slate-100');
      targetNav.classList.add('bg-indigo-600', 'text-white', 'font-medium');

      // Update URL query param without reloading
      const url = new URL(window.location);
      url.searchParams.set('tab', tabName);
      window.history.replaceState({}, '', url);

      // Auto-close sidebar on mobile
      if (window.innerWidth < 768) {
        document.getElementById('sidebar').classList.add('-translate-x-full');
      }
    }

    function openEditTaskModal(btn) {
      const id = btn.getAttribute('data-id');
      document.getElementById('editTaskForm').action = '/task/edit/' + id;
      document.getElementById('edit-type').value = btn.getAttribute('data-type');
      document.getElementById('edit-title').value = btn.getAttribute('data-title');
      document.getElementById('edit-chatid').value = btn.getAttribute('data-chatid');
      document.getElementById('edit-url').value = btn.getAttribute('data-url');
      document.getElementById('edit-bonus').value = btn.getAttribute('data-bonus');
      document.getElementById('edit-order').value = btn.getAttribute('data-order');
      document.getElementById('edit-enabled').value = btn.getAttribute('data-enabled');
      document.getElementById('editTaskModal').classList.remove('hidden');
    }

    function closeEditTaskModal() {
      document.getElementById('editTaskModal').classList.add('hidden');
    }

    // Activate initial tab from server/URL
    switchTab("{{ active_tab }}");
  </script>
</body>
</html>
"""


# ==========================================
# ROUTES
# ==========================================

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if request.form.get("username") == ADMIN_USER and request.form.get("password") == ADMIN_PASS:
            session["logged_in"] = True
            return redirect(url_for("dashboard"))
        flash("Invalid username or password.")
    return render_template_string(LOGIN_HTML)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
@login_required
def dashboard():
    settings = get_settings()
    active_tab = request.args.get("tab", "overview")
    search_q = request.args.get("q", "").strip()

    user_query = {"user_id": {"$type": "number"}}
    if search_q:
        if search_q.isdigit():
            user_query["user_id"] = int(search_q)
        else:
            user_query["$or"] = [
                {"full_name": {"$regex": search_q, "$options": "i"}},
                {"username": {"$regex": search_q, "$options": "i"}},
            ]

    users = list(users_col.find(user_query).sort("_id", -1).limit(50))
    logs = list(logs_col.find({}).sort("ts", -1).limit(50))
    tasks = list(tasks_col.find({}).sort("order", 1))
    videos = list(videos_col.find({}).sort("_id", -1).limit(50))

    stats = {
        "total_users": users_col.count_documents({"user_id": {"$type": "number"}}),
        "total_videos": videos_col.count_documents({}),
        "active_tasks": tasks_col.count_documents({"enabled": 1}),
        "pending_deletes": sent_videos_col.count_documents({}),
    }

    return render_template_string(
        DASHBOARD_HTML,
        db_name=MONGO_DB_NAME,
        settings=settings,
        stats=stats,
        users=users,
        logs=logs,
        tasks=tasks,
        videos=videos,
        search_q=search_q,
        active_tab=active_tab,
    )


@app.route("/settings", methods=["POST"])
@login_required
def update_settings():
    free_credits = max(0, int(request.form.get("daily_free_credits", 1)))
    delete_mins = max(1, int(request.form.get("auto_delete_minutes", 20)))

    settings_col.update_one(
        {"_id": "bot_config"},
        {
            "$set": {
                "daily_free_credits": free_credits,
                "auto_delete_minutes": delete_mins,
                "updated_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
            }
        },
        upsert=True,
    )
    flash(f"Settings updated: {free_credits} daily free video(s), {delete_mins} min auto-delete.")
    return redirect(url_for("dashboard", tab="settings"))


@app.route("/logs/clear", methods=["POST"])
@login_required
def clear_logs():
    logs_col.delete_many({})
    flash("Activity logs cleared.")
    return redirect(url_for("dashboard", tab="overview"))


@app.route("/user/action", methods=["POST"])
@login_required
def user_action():
    uid = int(request.form.get("user_id"))
    op = request.form.get("op")

    if op == "add_credit":
        users_col.update_one({"user_id": uid}, {"$inc": {"credits": 1}})
        flash(f"Added +1 credit to user {uid}.")
    elif op == "reset_today":
        cfg = get_settings()
        users_col.update_one(
            {"user_id": uid},
            {"$set": {"completed_tasks": [], "credits": cfg["daily_free_credits"]}},
        )
        flash(f"Reset daily credits & tasks for user {uid}.")
    elif op == "clear_watched":
        users_col.update_one({"user_id": uid}, {"$set": {"watched_videos": []}})
        flash(f"Cleared watched video history for user {uid}.")

    return redirect(url_for("dashboard", tab="users"))


@app.route("/task/add", methods=["POST"])
@login_required
def add_task():
    raw_chat = request.form.get("chat_id", "").strip()
    chat_id = int(raw_chat) if raw_chat.lstrip("-").isdigit() else raw_chat

    tasks_col.insert_one({
        "type": request.form.get("type", "channel"),
        "title": request.form.get("title", "Join now").strip(),
        "chat_id": chat_id,
        "url": request.form.get("url", "").strip(),
        "bonus_videos": int(request.form.get("bonus_videos", 1)),
        "order": 1,
        "enabled": 1,
    })
    flash("New task added.")
    return redirect(url_for("dashboard", tab="tasks"))


@app.route("/task/edit/<task_id>", methods=["POST"])
@login_required
def edit_task(task_id):
    raw_chat = request.form.get("chat_id", "").strip()
    chat_id = int(raw_chat) if raw_chat.lstrip("-").isdigit() else raw_chat

    tasks_col.update_one(
        {"_id": ObjectId(task_id)},
        {
            "$set": {
                "type": request.form.get("type", "channel"),
                "title": request.form.get("title", "Join now").strip(),
                "chat_id": chat_id,
                "url": request.form.get("url", "").strip(),
                "bonus_videos": int(request.form.get("bonus_videos", 1)),
                "order": int(request.form.get("order", 1)),
                "enabled": int(request.form.get("enabled", 1)),
            }
        },
    )
    flash("Task updated successfully.")
    return redirect(url_for("dashboard", tab="tasks"))


@app.route("/task/toggle/<task_id>", methods=["POST"])
@login_required
def toggle_task(task_id):
    doc = tasks_col.find_one({"_id": ObjectId(task_id)})
    if doc:
        new_state = 0 if int(doc.get("enabled", 0)) == 1 else 1
        tasks_col.update_one({"_id": ObjectId(task_id)}, {"$set": {"enabled": new_state}})
        flash("Task status updated.")
    return redirect(url_for("dashboard", tab="tasks"))


@app.route("/task/delete/<task_id>", methods=["POST"])
@login_required
def delete_task(task_id):
    tasks_col.delete_one({"_id": ObjectId(task_id)})
    flash("Task deleted.")
    return redirect(url_for("dashboard", tab="tasks"))


@app.route("/video/add", methods=["POST"])
@login_required
def add_video():
    videos_col.insert_one({
        "channel_id": int(request.form.get("channel_id")),
        "message_id": int(request.form.get("message_id")),
        "category": request.form.get("category", "vid65").strip(),
        "created_at": datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S"),
    })
    flash("Video added to MongoDB library.")
    return redirect(url_for("dashboard", tab="videos"))


@app.route("/video/delete/<video_id>", methods=["POST"])
@login_required
def delete_video(video_id):
    videos_col.delete_one({"_id": ObjectId(video_id)})
    flash("Video deleted from library.")
    return redirect(url_for("dashboard", tab="videos"))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=ADMIN_PORT, debug=False)