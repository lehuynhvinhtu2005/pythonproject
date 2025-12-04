from flask import Flask, render_template, request, redirect, url_for, session, flash
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, timedelta
from functools import wraps
from flask_mail import Mail, Message 
import random
import string
import os

# --- THƯ VIỆN MỚI CHO AI ---
import google.generativeai as genai
import markdown 
from dotenv import load_dotenv

# Load biến môi trường từ file .env
load_dotenv()

app = Flask(__name__)
app.config['SECRET_KEY'] = 'SMART_TASK_FINAL_KEY'

# --- CẤU HÌNH AI (Lấy từ .env để bảo mật) ---
api_key = os.getenv("GOOGLE_API_KEY")
if api_key:
    genai.configure(api_key=api_key)
else:
    print("⚠️ CẢNH BÁO: Không tìm thấy GOOGLE_API_KEY trong file .env")

# --- CẤU HÌNH EMAIL (GIỮ NGUYÊN CŨ) ---
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 587
app.config['MAIL_USE_TLS'] = True
app.config['MAIL_USERNAME'] = 'khanh2005hs@gmail.com' 
app.config['MAIL_PASSWORD'] = 'zrom ywgd hrum olhr' 
app.config['MAIL_DEFAULT_SENDER'] = 'khanh2005hs@gmail.com'

mail = Mail(app)

# --- CẤU HÌNH DB ---
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///users.db'
app.config['SQLALCHEMY_BINDS'] = {'task_data': 'sqlite:///tasks.db'}
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
db = SQLAlchemy(app)

# --- MODELS ---
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    password_hash = db.Column(db.String(200), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    email = db.Column(db.String(100), nullable=True)

class Task(db.Model):
    __bind_key__ = 'task_data'
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    title = db.Column(db.String(100), nullable=False)
    est_hours = db.Column(db.Float, nullable=False)
    actual_hours = db.Column(db.Float, default=0.0)
    due_date = db.Column(db.DateTime, nullable=False)
    task_type = db.Column(db.String(20))
    status = db.Column(db.String(20), default='Todo')
    progress = db.Column(db.Integer, default=0)
    warning_date = db.Column(db.DateTime)
    is_risk = db.Column(db.Boolean, default=False)
    assignee_id = db.Column(db.Integer, nullable=True)
    penalized_user_id = db.Column(db.Integer, nullable=True)
    last_assignee_name = db.Column(db.String(50), nullable=True)
    assignee = None 

# --- HELPERS ---
def manual_join(tasks):
    users = User.query.all()
    user_map = {u.id: u for u in users}
    for t in tasks:
        if t.assignee_id and t.assignee_id in user_map: t.assignee = user_map[t.assignee_id]
        else: t.assignee = None

def mask_email(email):
    if not email or '@' not in email: return email
    try:
        name, domain = email.split('@')
        if len(name) <= 2: return f"{name}***@{domain}"
        return f"{name[0]}***{name[-1]}@{domain}"
    except: return email

def run_ai_logic(task, user_map=None):
    now = datetime.now()
    if task.status != 'Done' and now > task.due_date:
        if task.status != 'Late':
            task.status = 'Late'
            user_name = "Unknown"
            if task.assignee_id and user_map and task.assignee_id in user_map:
                user_name = user_map[task.assignee_id].username
            task.penalized_user_id = task.assignee_id       
            task.last_assignee_name = user_name 
            flash(f"🚨 Task {task.code} quá hạn! Đã thu hồi.", "danger")
            task.assignee_id = None 
        return
    h = task.est_hours
    dw_days = h / 6 if h < 24 else 1.2 * (h / 4)
    task.warning_date = task.due_date - timedelta(days=dw_days)
    if now >= task.warning_date and task.progress < 50 and task.status != 'Done': task.is_risk = True
    else: task.is_risk = False

# --- DECORATORS ---
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session: return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if session.get('role') != 'Admin': return "Chỉ Admin", 403
        return f(*args, **kwargs)
    return decorated_function

# --- ROUTES ---
@app.route('/')
@login_required
def dashboard():
    user_id = session['user_id']
    role = session['role']
    tasks = Task.query.all()
    users = User.query.all()
    user_map = {u.id: u for u in users}

    for t in tasks: run_ai_logic(t, user_map)
    db.session.commit()
    manual_join(tasks)

    my_tasks = []      
    available_tasks = [] 
    member_data = {} 
    all_done_tasks = []
    chart_stats = [0, 0, 0, 0] 

    if role == 'Admin':
        for t in tasks:
            hours = t.est_hours
            if t.status == 'Late': chart_stats[1] += hours
            elif t.status == 'Done': chart_stats[2] += hours
            elif t.assignee_id is not None: chart_stats[3] += hours
            else: chart_stats[0] += hours

        all_done_tasks = [t for t in tasks if t.status == 'Done']
        all_done_tasks.sort(key=lambda x: x.id, reverse=True)
        all_members = [u for u in users if u.role == 'Member']
        for m in all_members:
            m_tasks = [t for t in tasks if t.assignee_id == m.id or t.penalized_user_id == m.id]
            m_tasks.sort(key=lambda x: (0 if x.status not in ['Done', 'Late'] else (1 if x.status == 'Done' else 2), not x.is_risk, x.due_date))
            total_done = sum(t.est_hours for t in m_tasks if t.status == 'Done' and t.assignee_id == m.id)
            penalty_val = sum(t.est_hours * 2 for t in tasks if t.penalized_user_id == m.id)
            member_data[m] = {'tasks': m_tasks, 'kpi': round(total_done - penalty_val, 1), 'penalty': round(penalty_val, 1)}
    else: 
        for t in tasks:
            hours = t.est_hours
            if t.assignee_id == user_id:
                if t.status == 'Done': chart_stats[2] += hours
                else: chart_stats[3] += hours
            if t.penalized_user_id == user_id: chart_stats[1] += hours
    
    chart_stats = [round(x, 1) for x in chart_stats]
    for t in tasks:
        if t.assignee_id == user_id: my_tasks.append(t)
        elif t.assignee_id is None and t.status != 'Done': available_tasks.append(t)

    def get_sort_priority(task):
        if task.status == 'Late': return 2
        if task.status == 'Done': return 1
        return 0
    my_tasks.sort(key=lambda x: (get_sort_priority(x), not x.is_risk, x.due_date))

    return render_template('dashboard.html', role=role, my_tasks=my_tasks, available_tasks=available_tasks, member_data=member_data, all_done_tasks=all_done_tasks, chart_stats=chart_stats, now=datetime.now())

@app.route('/create_task', methods=['POST'])
@admin_required
def create_task():
    code = request.form['code']
    if Task.query.filter_by(code=code).first():
        flash(f"❌ Mã {code} đã tồn tại!", "danger")
        return redirect(url_for('dashboard'))
    title = request.form['title']
    est = float(request.form['est_hours'])
    due = datetime.strptime(request.form['due_date'], '%Y-%m-%dT%H:%M')
    t_type = "Task Nhỏ" if est < 24 else "Task Lớn"
    db.session.add(Task(code=code, title=title, est_hours=est, due_date=due, task_type=t_type))
    db.session.commit()
    flash(f"✅ Đã tạo {code}", "success")
    return redirect(url_for('dashboard'))

@app.route('/create_member', methods=['POST'])
@admin_required
def create_member():
    username = request.form['username']
    if User.query.filter_by(username=username).first():
        flash("Tên tồn tại", "danger")
    else:
        db.session.add(User(username=username, password_hash=generate_password_hash(request.form['password']), role='Member'))
        db.session.commit()
        flash(f"✅ Đã tạo Member: {username}", "success")
    return redirect(url_for('dashboard'))

@app.route('/delete_member/<int:id>', methods=['POST'])
@admin_required
def delete_member(id):
    member = User.query.get_or_404(id)
    if member.role == 'Admin': return redirect(url_for('dashboard'))
    active_tasks = Task.query.filter_by(assignee_id=id).all()
    unfinished = [t for t in active_tasks if t.status not in ['Done', 'Late']]
    if unfinished:
        flash(f"⛔ {member.username} còn task đang làm!", "danger")
    else:
        for t in active_tasks:
            if t.status == 'Done': t.last_assignee_name = f"{member.username} (Đã xóa)"
            t.assignee_id = None 
        for t in Task.query.filter_by(penalized_user_id=id).all(): t.penalized_user_id = None
        db.session.delete(member)
        db.session.commit()
        flash(f"✅ Đã xóa nhân viên {member.username}.", "success")
    return redirect(url_for('dashboard'))

@app.route('/claim_task/<int:id>')
@login_required
def claim_task(id):
    if session['role'] == 'Admin': return redirect(url_for('dashboard'))
    task = Task.query.get(id)
    if task.assignee_id is None:
        task.assignee_id = session['user_id']
        task.status = 'Doing'
        db.session.commit()
    return redirect(url_for('dashboard'))

@app.route('/update_progress/<int:id>', methods=['POST'])
@login_required
def update_progress(id):
    task = Task.query.get(id)
    if task.assignee_id != session['user_id']: return "Lỗi", 403
    prog = int(request.form['progress'])
    task.progress = prog
    if prog == 100:
        task.status = 'Done'
        task.actual_hours = task.est_hours
        flash("🏆 Hoàn thành!", "success")
    db.session.commit()
    return redirect(url_for('dashboard'))

@app.route('/change_password', methods=['POST'])
@login_required
def change_password():
    user = User.query.get(session['user_id'])
    old_pass = request.form['old_password']
    new_pass = request.form['new_password']
    confirm_pass = request.form['confirm_password']
    
    if not check_password_hash(user.password_hash, old_pass):
        flash("❌ Mật khẩu cũ không đúng!", "danger")
    elif new_pass != confirm_pass:
        flash("❌ Xác nhận mật khẩu không khớp!", "danger")
    elif len(new_pass) < 3:
        flash("❌ Mật khẩu quá ngắn!", "danger")
    else:
        user.password_hash = generate_password_hash(new_pass)
        db.session.commit()
        flash("✅ Đổi mật khẩu thành công! Vui lòng đăng nhập lại.", "success")
        session.clear()
        return redirect(url_for('login'))
    return redirect(url_for('dashboard'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        user = User.query.filter_by(username=request.form['username']).first()
        if user and check_password_hash(user.password_hash, request.form['password']):
            session['user_id'] = user.id
            session['role'] = user.role
            # Logic OTP/2FA tạm thời comment như file gốc để dễ test
            # if user.role == 'Admin': ...
            return redirect(url_for('dashboard'))
        flash("Sai thông tin", "danger")
    return render_template('login.html')

@app.route('/verify_2fa', methods=['GET', 'POST'])
def verify_2fa():
    if 'user_id' not in session: return redirect(url_for('login'))
    if request.method == 'POST':
        if request.form['otp'] == session.get('otp'):
            session['2fa_verified'] = True
            session.pop('otp', None)
            return redirect(url_for('dashboard'))
        flash("Sai OTP", "danger")
    return render_template('verify_2fa.html', email=session.get('masked_email'))

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

# --- LOGIC API CHATBOX (PHẦN MỚI THÊM VÀO) ---
def get_system_context():
    """Tạo báo cáo thời gian thực cho AI đọc"""
    tasks = Task.query.all()
    users = User.query.all()
    
    total_tasks = len(tasks)
    late_tasks = [t for t in tasks if t.status == 'Late']
    done_tasks = [t for t in tasks if t.status == 'Done']
    doing_tasks = [t for t in tasks if t.status == 'Doing']
    risk_tasks = [t for t in tasks if t.is_risk]
    
    context = f"""
    Bạn là trợ lý ảo Admin của hệ thống Smart Task. Trả lời ngắn gọn, chuyên nghiệp bằng Tiếng Việt.
    Dữ liệu hệ thống hiện tại:
    - Tổng số task: {total_tasks}
    - Hoàn thành: {len(done_tasks)}
    - Đang làm: {len(doing_tasks)}
    - Cần chú ý (Trễ/Thu hồi): {len(late_tasks)}
    - Rủi ro cao: {len(risk_tasks)}
    
    Chi tiết nhân viên (KPI = Giờ làm xong - Giờ phạt):
    """
    for u in users:
        if u.role == 'Member':
            m_tasks = [t for t in tasks if t.assignee_id == u.id or t.penalized_user_id == u.id]
            done_val = sum(t.est_hours for t in m_tasks if t.status == 'Done' and t.assignee_id == u.id)
            penalty_val = sum(t.est_hours * 2 for t in tasks if t.penalized_user_id == u.id)
            kpi = done_val - penalty_val
            context += f"- {u.username}: KPI {round(kpi,1)} (Xong {done_val}h, Phạt {penalty_val}h).\n"
            
    context += "\nHãy phân tích dữ liệu trên để trả lời Admin."
    return context

@app.route('/api/chat', methods=['POST'])
@admin_required
def chat_api():
    try:
        if not os.getenv("GOOGLE_API_KEY"):
            return {'reply': "⚠️ Lỗi Server: Chưa cấu hình API Key trong file .env"}
            
        data = request.json
        user_msg = data.get('message', '')
        
        context = get_system_context()
        model = genai.GenerativeModel('gemini-1.5-flash')
        
        response = model.generate_content(context + "\n\nAdmin hỏi: " + user_msg)
        return {'reply': markdown.markdown(response.text)}
    except Exception as e:
        print(f"AI Error: {e}")
        return {'reply': "Hệ thống AI đang quá tải hoặc lỗi mạng. Vui lòng thử lại sau."}

if __name__ == '__main__':
    with app.app_context(): db.create_all()
    app.run(debug=True)