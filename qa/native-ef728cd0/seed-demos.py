"""Two entirely synthetic saved explanations in a disposable test profile."""
import sqlite3, time, json
from pathlib import Path

def seed_demos(workspace):
    db=Path(workspace)/'data/user/chat_history.db'
    db.parent.mkdir(parents=True,exist_ok=True)
    conn=sqlite3.connect(db)
    with conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,title TEXT NOT NULL DEFAULT 'New conversation',
         created_at REAL NOT NULL,updated_at REAL NOT NULL,compressed_summary TEXT DEFAULT '',summary_up_to_msg_id INTEGER DEFAULT 0,
         preferences_json TEXT DEFAULT '{}',deleted_at REAL DEFAULT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT,
         session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,role TEXT NOT NULL,content TEXT NOT NULL DEFAULT '',
         capability TEXT DEFAULT '',events_json TEXT DEFAULT '',attachments_json TEXT DEFAULT '',metadata_json TEXT DEFAULT '{}',
         created_at REAL NOT NULL,parent_message_id INTEGER)""")
        now=time.time()-120
        for code,subject,q,a in [
            ('h023','反比例函数','双曲线上的点动起来，围起来的长方形会跟着变大吗？','拖动点 P 看矩形的面积。'),
            ('g004','角平分线','两条平行线中间的折角动了，两条角平分线的夹角怎么变？','拖动折点 E，比较折角和两条角平分线的夹角。')]:
            sid='qa-history-'+code
            conn.execute('INSERT INTO sessions(id,title,created_at,updated_at) VALUES(?,?,?,?)',(sid,subject,now,now+1))
            parent=None
            for role,text in [('user',q),('assistant',a)]:
                event=dict(source='chat',stage='responding',timestamp=now)
                events=[] if role=='user' else [dict(event,type='content',content=text,metadata={}),dict(event,type='result',content='',metadata=dict(response=text,interactive_experiment='math-model-'+code,interactive_experiment_anchor=text))]
                parent=conn.execute("INSERT INTO messages(session_id,role,content,capability,events_json,attachments_json,created_at,parent_message_id) VALUES(?,?,?,'chat',?,'[]',?,?)",(sid,role,text,json.dumps(events,ensure_ascii=False),now,parent)).lastrowid
                now+=1
    conn.close()
