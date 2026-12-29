import os,re,json,sqlite3,secrets,csv,io,calendar,urllib.request,urllib.parse,xml.etree.ElementTree as ET,smtplib,string
from email.message import EmailMessage
from datetime import datetime,date,timedelta
from zoneinfo import ZoneInfo
from flask import Flask,g,request,session,redirect,url_for,render_template as R,flash,abort,Response,jsonify
from werkzeug.security import generate_password_hash as H,check_password_hash as C

DATA=os.environ.get('DATA_DIR','data'); os.makedirs(DATA,exist_ok=True)
DB=os.path.join(DATA,'tracker.db')
OWNERS={'00010001','00010002'}   # owners: never imported
QUOTA={'Casual':12,'Sick':12,'Earned':15}
app=Flask(__name__)
key=os.path.join(DATA,'secret')
if not os.path.exists(key): open(key,'w').write(secrets.token_hex(32))
app.config.update(SECRET_KEY=open(key).read(),MAX_CONTENT_LENGTH=5*1024*1024,SESSION_COOKIE_SAMESITE='Lax',
 SESSION_COOKIE_SECURE=os.environ.get('HTTPS')=='1')
SCHEMA='''
create table if not exists employees(id integer primary key,emp_id text unique not null,name text not null,department text,designation text,email text,phone text,address text,joined text,password text,active integer default 1);
create table if not exists punches(id integer primary key,emp_id text,ts text,kind text,lat real,lng real,source text,unique(emp_id,ts));
create table if not exists leaves(id integer primary key,emp_id text,type text,start text,end text,reason text,status text default 'Pending');
create table if not exists holidays(id integer primary key,date text,title text);
create table if not exists events(id integer primary key,date text,title text,details text);
create table if not exists news(day text primary key,body text);'''
# table -> editable columns
CRUD={'employees':'emp_id name department designation email phone address joined active','punches':'emp_id ts kind lat lng source','holidays':'date title','events':'date title details'}

def now(): return datetime.now(ZoneInfo('Asia/Kolkata')).replace(tzinfo=None)
def db():
    if 'db' not in g:
        g.db=sqlite3.connect(DB); g.db.row_factory=sqlite3.Row
    return g.db
def q(sql,*a): return db().execute(sql,a).fetchall()
def run(sql,*a):
    c=db().execute(sql,a); db().commit(); return c
@app.teardown_appcontext
def close(_):
    if 'db' in g: g.db.close()
with sqlite3.connect(DB) as c:
    c.executescript(SCHEMA)
    if not c.execute('select 1 from holidays').fetchone():
        for y in (2026,2027):
            for d,t in (('01-26','Republic Day'),('05-01','May Day'),('08-15','Independence Day'),('10-02','Gandhi Jayanti'),('11-01','Kannada Rajyotsava'),('12-25','Christmas')):
                c.execute('insert into holidays(date,title) values(?,?)',(f'{y}-{d}',t))

@app.before_request
def guard():
    if 'csrf' not in session: session['csrf']=secrets.token_hex(16)
    if request.method=='POST' and request.form.get('csrf')!=session['csrf']: abort(400)
    if request.endpoint in ('login','static','health'): return
    u=session.get('user')
    if not u: return redirect(url_for('login'))
    if u!='admin' and not q('select 1 from employees where emp_id=? and active=1',u):
        session.clear(); return redirect(url_for('login'))
    if request.path.startswith('/admin') and u!='admin': abort(403)

@app.get('/health')
def health(): return 'ok'
@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        u,p=request.form['user'].strip(),request.form['password']
        ap=os.environ.get('ADMIN_PASSWORD')
        if u=='admin':
            if not ap:
                flash('ADMIN_PASSWORD is not set on the server. Set it in your terminal before running app.py.')
                return R('login.html')
            ok=secrets.compare_digest(p.encode(),ap.encode())
        else:
            r=q('select password from employees where emp_id=? and active=1',u)
            ok=bool(r and r[0][0] and C(r[0][0],p))
        if ok:
            session.clear(); session['user']=u; return redirect('/')
        flash('Wrong ID or password. Use your full Employee ID (e.g. 00003003) and check that a password is set.')
    return R('login.html')
@app.post('/logout')
def logout():
    session.clear(); return redirect('/login')

LINE=re.compile(r'^\s*\d+\s+\d+\s+(\d+)\s+(.*?)\s+\d+\s+\S+\s+(DutyOn|DutyOff)\b.*?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s*$')
def import_log(raw):
    text=raw.decode('utf-16' if raw[:2] in (b'\xff\xfe',b'\xfe\xff') else 'utf-8-sig','replace')
    added=dup=owner=bad=0
    for line in text.splitlines():
        m=LINE.match(line)
        if not m:
            bad+=bool(line.strip()) and not line.lstrip().startswith('No'); continue
        e,name,kind,ts=m.groups()
        if e in OWNERS: owner+=1; continue
        db().execute('insert or ignore into employees(emp_id,name) values(?,?)',(e,' '.join(name.split())))
        n=db().execute("insert or ignore into punches(emp_id,ts,kind,source) values(?,?,?,'device')",(e,ts,kind)).rowcount
        added+=n; dup+=1-n
    db().commit()
    return f'{added} punches added, {dup} duplicates, {owner} owner rows skipped, {bad} unreadable lines.'

def month_report(emp,ym):
    y,m=map(int,ym.split('-')); days={}
    for p in q('select ts,kind from punches where emp_id=? and ts like ? order by ts',emp,ym+'%'):
        days.setdefault(p['ts'][:10],[]).append(p)
    hol={r['date']:r['title'] for r in q('select * from holidays')}
    lv=q("select * from leaves where emp_id=? and status='Approved'",emp)
    first=q('select min(substr(ts,1,10)) from punches where emp_id=?',emp)[0][0]
    rows=[];total={}
    for n in range(1,calendar.monthrange(y,m)[1]+1):
        d=date(y,m,n); s=d.isoformat(); ps=days.get(s,[]); i=o=''; hrs=0; st=''
        if ps:
            if len(ps)>1: i,o=ps[0]['ts'][11:16],ps[-1]['ts'][11:16]
            elif ps[0]['kind']=='DutyOn': i=ps[0]['ts'][11:16]
            else: o=ps[0]['ts'][11:16]
            if i and o:
                hrs=round((datetime.fromisoformat(ps[-1]['ts'])-datetime.fromisoformat(ps[0]['ts'])).seconds/3600,2)
                st='Present' if hrs>=4.5 else 'Half day'
            else: st='Missing punch'
        elif s in hol: st='Holiday'
        elif d.weekday()==6: st='Weekly off'
        elif any(l['start']<=s<=l['end'] for l in lv): st='Leave'
        elif first and first<=s<now().date().isoformat(): st='Absent'
        if st: total[st]=total.get(st,0)+1
        rows.append((s,d.strftime('%a'),i,o,hrs or '',st))
    return rows,total

def month_arg():
    m=request.args.get('month','')
    return m if re.fullmatch(r'20\d\d-(0[1-9]|1[0-2])',m) else now().strftime('%Y-%m')

@app.get('/')
def home():
    u=session['user']; t=now().date().isoformat()
    upcoming=q('select * from events where date>=? order by date limit 5',t)
    if u=='admin':
        stats={'Active employees':q('select count(*) from employees where active=1')[0][0],
          'Punched today':q('select count(distinct emp_id) from punches where ts like ?',t+'%')[0][0],
          'Leaves pending':q("select count(*) from leaves where status='Pending'")[0][0]}
        return R('home.html',stats=stats,events=upcoming,emps=q('select * from employees order by name'))
    return R('home.html',events=upcoming,today=q('select * from punches where emp_id=? and ts like ? order by ts',u,t+'%'))

@app.post('/punch')
def punch():
    u=session['user']
    if u=='admin': abort(403)
    try:
        lat,lng=float(request.form['lat']),float(request.form['lng'])
        assert -90<=lat<=90 and -180<=lng<=180
    except (ValueError,AssertionError):
        flash('Allow location access to punch.'); return redirect('/')
    kind='DutyOn' if request.form.get('kind')=='DutyOn' else 'DutyOff'
    run("insert or ignore into punches(emp_id,ts,kind,lat,lng,source) values(?,?,?,?,?,'web')",u,now().strftime('%Y-%m-%d %H:%M:%S'),kind,lat,lng)
    flash('Punched in.' if kind=='DutyOn' else 'Punched out.'); return redirect('/')

@app.get('/attendance')
def attendance():
    u=session['user']; ym=month_arg()
    emp=request.args.get('emp','') if u=='admin' else u
    emps=q('select emp_id,name from employees order by name') if u=='admin' else []
    if not emp and emps: emp=emps[0]['emp_id']
    rows,total=month_report(emp,ym)
    if request.args.get('csv'):
        out=io.StringIO(); w=csv.writer(out); w.writerow('Date Day In Out Hours Status'.split()); w.writerows(rows)
        return Response(out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':f'attachment; filename=attendance-{ym}.csv'})
    return R('attendance.html',rows=rows,total=total,month=ym,emp=emp,emps=emps)

@app.route('/leaves',methods=['GET','POST'])
def leaves():
    u=session['user']; f=request.form
    if request.method=='POST':
        if u=='admin':
            if f['status'] in ('Approved','Rejected'): run('update leaves set status=? where id=?',f['status'],f['id'])
        else:
            try: s,e=date.fromisoformat(f['start']),date.fromisoformat(f['end'])
            except ValueError: abort(400)
            if e<s or f['type'] not in QUOTA: flash('Check the dates and leave type.')
            elif q("select 1 from leaves where emp_id=? and status!='Rejected' and start<=? and end>=?",u,f['end'],f['start']): flash('You already applied for these dates.')
            else:
                run('insert into leaves(emp_id,type,start,end,reason) values(?,?,?,?,?)',u,f['type'],f['start'],f['end'],f['reason']); flash('Leave applied.')
        return redirect('/leaves')
    rows=q('select l.*,e.name from leaves l join employees e using(emp_id)'+('' if u=='admin' else ' where l.emp_id=?')+' order by l.id desc',*([] if u=='admin' else [u]))
    used={k:0 for k in QUOTA}
    for r in rows:
        if r['status']=='Approved' and r['start'][:4]==str(now().year):
            used[r['type']]+=(date.fromisoformat(r['end'])-date.fromisoformat(r['start'])).days+1
    return R('leaves.html',rows=rows,balance={k:v-used[k] for k,v in QUOTA.items()})

@app.route('/profile',methods=['GET','POST'])
def profile():
    u=session['user']
    if u=='admin': return redirect('/')
    r=q('select * from employees where emp_id=?',u)[0]; f=request.form
    if request.method=='POST':
        updated=[]
        for col,label in (('email','Email'),('phone','Phone'),('address','Address')):
            if col in f:
                run(f'update employees set {col}=? where emp_id=?',f.get(col,'').strip() or None,u)
                updated.append(label)
        new_pw=f.get('new','')
        confirm_pw=f.get('confirm')
        pw_only='new' in f and not updated
        if new_pw:
            if confirm_pw is not None and new_pw!=confirm_pw:
                flash('Password not changed: new passwords do not match.')
            elif len(new_pw)<8 or not r['password'] or not C(r['password'],f.get('old','')):
                flash('Password not changed: check your current password and use 8+ characters.')
            else:
                run('update employees set password=? where emp_id=?',H(new_pw),u)
                flash('Password updated.' if pw_only else 'Profile and password updated.')
        elif pw_only:
            flash('Enter a new password (8+ characters).')
        elif updated:
            flash(f'{updated[0]} updated.' if len(updated)==1 else 'Profile saved.')
        return redirect('/profile')
    return R('profile.html',e=r)

@app.get('/calendar')
def cal():
    return R('calendar.html',holidays=q('select * from holidays where date>=? order by date',f'{now().year}-01-01'),events=q('select * from events order by date desc'))

def smtp_ready():
    return all(os.environ.get(k) for k in ('SMTP_HOST','SMTP_USER','SMTP_PASS'))

def generate_temp_password(length=10):
    alphabet=string.ascii_letters+string.digits+'!@#$'
    while True:
        pw=''.join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in pw) and any(c.isupper() for c in pw)
                and any(c.isdigit() for c in pw)):
            return pw

def send_credential_email(to_email,name,emp_id,password,login_url):
    host=os.environ.get('SMTP_HOST','')
    port=int(os.environ.get('SMTP_PORT','587'))
    user=os.environ.get('SMTP_USER','')
    pw=os.environ.get('SMTP_PASS','')
    sender=os.environ.get('SMTP_FROM',user)
    msg=EmailMessage()
    msg['Subject']='Your Einnovior Tracker Login Credentials'
    msg['From']=sender
    msg['To']=to_email
    msg.set_content(
        f'Hi {name},\n\n'
        f'Your Einnovior Tracker account is ready.\n\n'
        f'Login URL: {login_url}\n'
        f'Employee ID: {emp_id}\n'
        f'Temporary Password: {password}\n\n'
        f'Please sign in and change your password from Profile.\n\n'
        f'— Einnovior Technologies'
    )
    if port==465:
        with smtplib.SMTP_SSL(host,port,timeout=15) as s:
            s.login(user,pw); s.send_message(msg)
    else:
        with smtplib.SMTP(host,port,timeout=15) as s:
            s.starttls(); s.login(user,pw); s.send_message(msg)

@app.route('/admin/<t>',methods=['GET','POST'])
def admin(t):
    if t not in CRUD: abort(404)
    cols=CRUD[t].split(); f=request.form
    if request.method=='POST':
        rid=f.get('id')
        try:
            if f.get('delete'): run(f'delete from {t} where id=?',rid)
            else:
                vals=[f.get(c,'').strip() or None for c in cols]
                if t=='employees' and vals[0] in OWNERS|{'admin'}: raise sqlite3.IntegrityError
                if t=='punches': datetime.fromisoformat(vals[1] or '')
                if t in ('holidays','events'): date.fromisoformat(vals[0] or '')
                if rid: run(f'update {t} set '+','.join(c+'=?' for c in cols)+' where id=?',*vals,rid)
                else: rid=run(f'insert into {t}({",".join(cols)}) values({",".join("?"*len(cols))})',*vals).lastrowid
                if t=='employees' and f.get('password'): run('update employees set password=? where id=?',H(f['password']),rid)
            flash('Saved.')
        except (sqlite3.IntegrityError,ValueError): flash('Not saved: check required fields, date format and duplicate or reserved IDs.')
        return redirect(request.full_path.rstrip('?'))
    s=request.args.get('s','')
    rows=q(f'select * from {t} where '+'||\' \'||'.join(f"ifnull({c},'')" for c in cols)+' like ? order by id desc limit 100',f'%{s}%')
    emp_names={r['emp_id']:r['name'] for r in q('select emp_id,name from employees')} if t=='punches' else {}
    return R('table.html',t=t,cols=cols,rows=rows,s=s,emp_names=emp_names,smtp_ready=smtp_ready(),login_url=url_for('login',_external=True))

@app.post('/admin/employees/<int:rid>/credentials')
def employee_credentials(rid):
    rows=q('select id,emp_id,name,email,phone,active from employees where id=?',rid)
    if not rows: return jsonify(ok=False,error='Employee not found.'),404
    emp=rows[0]
    send_only=request.form.get('send_only')=='1'
    pw=(request.form.get('password') or '').strip()
    if send_only:
        if not pw: return jsonify(ok=False,error='Set a password first before emailing.'),400
    else:
        if not pw: pw=generate_temp_password()
        if len(pw)<8: return jsonify(ok=False,error='Password must be at least 8 characters.'),400
        run('update employees set password=? where id=?',H(pw),rid)
    login_url=url_for('login',_external=True)
    message=(
        f"Hi {emp['name']},\n\n"
        f"Your Einnovior Tracker account is ready.\n"
        f"Login URL: {login_url}\n"
        f"Employee ID: {emp['emp_id']}\n"
        f"Password: {pw}\n\n"
        f"Please sign in and update your password from Profile."
    )
    email_sent=False; email_error=''
    if request.form.get('send_email')=='1':
        if not emp['email']: email_error='No email address saved for this employee.'
        elif not smtp_ready(): email_error='SMTP email is not configured on the server (set SMTP_HOST, SMTP_USER, SMTP_PASS).'
        else:
            try:
                send_credential_email(emp['email'],emp['name'],emp['emp_id'],pw,login_url)
                email_sent=True
            except Exception as ex:
                email_error=f'Could not send email: {ex}'
    resp=jsonify(
        ok=True,
        emp_id=emp['emp_id'],
        name=emp['name'],
        email=emp['email'] or '',
        phone=emp['phone'] or '',
        password=pw,
        login_url=login_url,
        message=message,
        email_sent=email_sent,
        email_error=email_error,
    )
    resp.headers['Cache-Control']='no-store'
    return resp

@app.post('/admin/import')
def upload():
    fl=request.files.get('log')
    flash(import_log(fl.read()) if fl and fl.filename.lower().endswith('.txt') else 'Choose a .txt log file.')
    return redirect('/')

TOPICS={'PCB':'PCB design','Embedded systems':'embedded systems','AI':'artificial intelligence','Technology':'technology'}
@app.get('/news')
def news():
    day=now().date().isoformat(); r=q('select body from news where day=?',day)
    if r: data=json.loads(r[0][0])
    else:
        data={}
        for name,term in TOPICS.items():
            try:
                url='https://news.google.com/rss/search?hl=en-IN&gl=IN&ceid=IN:en&q='+urllib.parse.quote(term+' when:2d')
                root=ET.fromstring(urllib.request.urlopen(url,timeout=6).read())
                data[name]=[(i.findtext('title'),i.findtext('link')) for i in root.iter('item')][:8]
            except Exception: data[name]=[]
        if all(data.values()): run('insert or replace into news values(?,?)',day,json.dumps(data))
    return R('news.html',data=data,day=day,days=q('select day from news order by day desc limit 30'))

if __name__=='__main__': app.run(port=5000)
