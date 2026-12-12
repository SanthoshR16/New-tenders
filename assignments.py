"""Optional assignments, isolated from bid decisions and legacy sync."""
import os, json, secrets, hashlib, hmac, re, sqlite3
from datetime import datetime,timezone
from contextlib import contextmanager
from flask import request,abort,jsonify,render_template_string

def install(app,member,gate):
    @contextmanager
    def db():
        local=app.testing and app.config.get('ASSIGN_TEST_DB')
        if local:
            conn=sqlite3.connect(local)
            conn.execute('BEGIN IMMEDIATE')
        else:
            import psycopg2
            url=os.environ.get('ASSIGN_DATABASE_URL')
            if not url:abort(503)
            conn=psycopg2.connect(url,sslmode='verify-full',sslrootcert=os.getenv('ASSIGN_CA','/etc/ssl/certs/ca-certificates.crt'),connect_timeout=8)
        try:
            cursor=conn.cursor()
            def run(sql,args=()):
                cursor.execute(sql if local else sql.replace('?','%s'),args)
                return cursor
            run('CREATE TABLE IF NOT EXISTS assignment_cards (id TEXT PRIMARY KEY, card TEXT NOT NULL, history TEXT NOT NULL)')
            yield run,('' if local else ' FOR UPDATE')
            conn.commit()
        finally:conn.close()

    def key():
        secret=os.getenv('ASSIGN_SYNC_SECRET','') if app.testing else app.secret_key or ''
        if len(secret)<32:abort(503)
        return secret.encode()

    def signature(ref):
        return hmac.new(key(),('assignment:'+ref).encode(),hashlib.sha256).hexdigest()

    @app.after_request
    def privacy(response):
        if request.path.startswith('/assign/'):
            response.headers.update({'Cache-Control':'no-store','Referrer-Policy':'strict-origin','X-Frame-Options':'DENY','X-Robots-Tag':'noindex, nofollow','X-Content-Type-Options':'nosniff'})
        return response

    @app.post('/assign/sync')
    def sync():
        auth=request.headers.get('Authorization','')
        expected=hashlib.sha256(key()).hexdigest() if app.testing else '19eb44e116aa4f283990ad3f61820b287c7c70ae97562838c92a12661c63af45'
        if not auth.startswith('Bearer ') or not secrets.compare_digest(hashlib.sha256(auth[7:].encode()).hexdigest(),expected):abort(403)
        data=request.get_json()
        if data=={'history':True}:
            with db() as (run,_):
                return jsonify({k:json.loads(v) for k,v in run('SELECT id,history FROM assignment_cards').fetchall()})
        ref=data['ref']
        if not re.fullmatch('[A-Z0-9-]+',ref):abort(400)
        card=data['card']
        if not all(card.get(k) for k in ('number','location','due','items','manufacturers')):abort(400)
        if not re.fullmatch('[A-Z0-9/-]+',card['number']):abort(400)
        for entries in (card['items'],card['manufacturers']):
            if not isinstance(entries,dict) or not all(re.fullmatch('[A-Za-z0-9_-]+',k) for k in entries):abort(400)
        if any(not isinstance(v,list) or len(v)!=3 for v in card['items'].values()):abort(400)
        if any(not isinstance(v,str) or not v.strip() for v in card['manufacturers'].values()):abort(400)
        with db() as (run,lock):
            run('INSERT INTO assignment_cards VALUES(?,?,?) ON CONFLICT(id) DO NOTHING',(ref,json.dumps(card),'[]'))
            old=json.loads(run('SELECT card FROM assignment_cards WHERE id=?'+lock,(ref,)).fetchone()[0])
            if old['items']!=card['items'] or old['number']!=card['number']:abort(409)
            run('UPDATE assignment_cards SET card=? WHERE id=?',(json.dumps(card),ref))
        return jsonify(path='/assign/'+ref+'/'+signature(ref))

    @app.route('/assign/<ref>/<token>',methods=['GET','POST'])
    def assign(ref,token):
        if not secrets.compare_digest(signature(ref).encode(),token.encode()):abort(404)
        if not member():return gate()
        if member() not in ('Developer','Kamal Sir','Uday Sir'):abort(403)
        origin='http://localhost' if app.testing else 'https://new-tenders.onrender.com'
        if request.method=='POST' and request.headers.get('Origin')!=origin:abort(403)
        with db() as (run,lock):
            result=run('SELECT card,history FROM assignment_cards WHERE id=?'+lock,(ref,)).fetchone()
            if not result:abort(404)
            card,events=map(json.loads,result)
            previous=events[-1]['choices'] if events else {}
            message=''
            if request.method=='POST':
                if request.form.get('version')!=str(len(events)):abort(409,'Assignments changed. Reload to review them.')
                if set(request.form)-{'version'}!=set(card['items']):abort(400)
                choices={i:request.form[i] for i in card['items'] if request.form[i]}
                if any(v not in card['manufacturers'] for v in choices.values()):abort(400)
                if previous!=choices:
                    lines=[card['items'][i][0]+' — '+card['manufacturers'][v] for i,v in choices.items()]
                    summary='MANUFACTURER ASSIGNMENT CONFIRMED\n\nIND No: '+card['number']+'\n\n'+'\n'.join(f'{n}. {line}' for n,line in enumerate(lines,1)) if lines else ''
                    events.append(dict(id=hashlib.sha256(signature(ref).encode()).hexdigest()+'-'+str(len(events)+1),time=datetime.now(timezone.utc).isoformat(),by=member(),choices=choices,lines=lines,summary=summary))
                    run('UPDATE assignment_cards SET history=? WHERE id=?',(json.dumps(events),ref))
                    previous=choices
                    message='Assignments saved.'
                else:message='No changes.'
            return render_template_string(HTML,c=card,selected=previous,version=len(events),message=message,
                fresh=message=='Assignments saved.',
                summary=events[-1]['summary'] if events and events[-1]['by']==member() else '',
                event_id=events[-1]['id'] if events else '')


HTML = '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">\n<title>Assign manufacturers</title>\n<style>*{box-sizing:border-box}body{background:#f1f6f7;color:#17344a;font:16px/1.5 system-ui;margin:auto;max-width:640px;padding:18px;overflow-wrap:anywhere}header,section{background:white;padding:18px;border-radius:14px;margin-bottom:14px}small{color:#00675e;font-weight:700}h1{font-size:22px;margin:8px 0}input,select,button{display:block;width:100%;min-width:0;padding:12px;margin-top:10px;border:1px solid #bdced5;border-radius:8px;background:white;font:inherit;color:inherit}button{background:#006b5d;color:white;font-weight:700}p{margin:8px 0}#receipt{border:1px solid #90d6bb;background:#edfff6;text-align:center;color:#075b49}\n#receipt b{font-size:21px;display:block}#receipt pre{text-align:left;white-space:pre-wrap;font:14px/1.5 system-ui;background:white;padding:13px;border-radius:10px}\n#receipt a{display:block;background:#006b5d;color:white;padding:13px;border-radius:9px;text-decoration:none;font-weight:650}\n.tick{display:inline-block;background:#008565;color:white;border-radius:50%;width:54px;line-height:54px;font-size:32px;margin-bottom:8px}\n@media(prefers-reduced-motion:no-preference){.saved .tick{animation:pop .55s ease-out}@keyframes pop{0%{opacity:0;transform:scale(.3)}65%{transform:scale(1.16)}100%{transform:scale(1)}}}\n</style>\n<header><small>KPPP · ASSIGN MANUFACTURERS</small><h1>{{c.number}}</h1>{{c.location}}<br>Due {{c.due}}<p>{{c[\'items\']|length}} items · Assign any items you choose.</p></header>\n{% if message or summary %}<section id="receipt" role="status" class="{{\'saved\' if fresh else \'\'}}">\n<span class="tick" aria-hidden="true">✓</span><b>{{message or \'Saved assignment\'}}</b>\n{% if summary %}<pre>{{summary}}</pre>\n<p>Choose <strong>New tenders</strong> in WhatsApp, then tap <strong>Send</strong>.</p>\n<a id="share" rel="noreferrer" href="https://wa.me/?text={{summary|urlencode}}">Open WhatsApp</a>\n<p id="hint">{{\'Opening WhatsApp…\' if fresh else \'Only send if this update has not already been shared.\'}}</p>\n{% elif fresh %}<p>All items are unassigned.</p>{% endif %}</section>{% endif %}\n<form method="post"><input type="hidden" name="version" value="{{version}}">\n{% for id,item in c[\'items\'].items() %}<section><b>{{loop.index}}. {{item[0]}}</b><p>Quantity · {{item[1]}} {{item[2]}}</p>\n<input type="search" aria-label="Search manufacturer for {{item[0]}}" placeholder="Search manufacturers" autocomplete="off">\n<select name="{{id}}" aria-label="Manufacturer for {{item[0]}}"><option value="">Unassigned</option>\n{% for mid,name in c.manufacturers.items() %}<option value="{{mid}}" {% if selected.get(id)==mid %}selected{% endif %}>{{name}}</option>{% endfor %}</select></section>{% endfor %}\n<button>Assign</button></form>\n<script>for(const input of document.querySelectorAll(\'input[type=search]\')){\nconst select=input.nextElementSibling, options=[...select.options];\ninput.oninput=()=>{const value=select.value;select.replaceChildren(...options.filter(o=>!o.value||o.value===value||o.text.toLowerCase().includes(input.value.trim().toLowerCase())));select.value=value}\n} \nconst receipt=document.getElementById(\'receipt\'),share=document.getElementById(\'share\');\nconst form=document.querySelector(\'form\');\nform.onsubmit=()=>{const b=form.querySelector(\'button\');b.disabled=true;b.textContent=\'Saving…\'};\nlet timer;\nfunction stopAuto(){clearTimeout(timer)}\nif(receipt?.classList.contains(\'saved\')){\n receipt.scrollIntoView({block:\'start\'});\n history.replaceState(null,\'\',location.href);\n}\nif(share){\n const key=\'kppp-share-\'+{{event_id|tojson}};\n const hint=document.getElementById(\'hint\');\n const note=()=>{hint.textContent=\'WhatsApp requested. Check New tenders before sharing again.\';share.textContent=\'Reopen WhatsApp\'};\n share.onclick=e=>{\n stopAuto();\n if(sessionStorage.getItem(key)&&!confirm(\'Open this message again? Check New tenders first to avoid a duplicate.\')){e.preventDefault();return}\n sessionStorage.setItem(key,\'opened\');note();\n };\n if(sessionStorage.getItem(key))note();\n else if(receipt.classList.contains(\'saved\')){\n timer=setTimeout(()=>{if(!document.hidden)share.click()},1900);\n document.addEventListener(\'visibilitychange\',stopAuto,{once:true});\n }\n form.addEventListener(\'input\',()=>{stopAuto();receipt.hidden=true});\n}\n</script></html>\n'
