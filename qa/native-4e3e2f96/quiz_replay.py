"""Replay the same first, complete, late-intent exercise call on both code versions."""
import json, os, threading, time
from pathlib import Path
from http.server import ThreadingHTTPServer

folder=Path(__file__).parent.parent/'native-9719ddda'
from http.server import BaseHTTPRequestHandler

class StreamHandler(BaseHTTPRequestHandler):
    def reply(self, payload, *, deltas=None, hold_seconds=.6):
        stream = payload.get("stream")
        model = payload.get("model", "deepseek-flash")
        self.send_response(200)
        if not stream:
            body = json.dumps({"id":"fixture","object":"chat.completion","created":int(time.time()),"model":model,
                               "choices":[{"index":0,"message":{"role":"assistant",**deltas[0]},
                                           "finish_reason":"stop"}]}).encode()
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for index, delta in enumerate([{"role":"assistant"}, *deltas, {}]):
            finish = None if index <= len(deltas) else "tool_calls" if "tool_calls" in deltas[0] else "stop"
            item = {"id":"fixture","object":"chat.completion.chunk","created":int(time.time()),
                    "model":model,"choices":[{"index":0,"delta":delta,"finish_reason":finish}]}
            self.wfile.write(("data: " + json.dumps(item,ensure_ascii=False) + "\n\n").encode())
            self.wfile.flush()
            if index == 1 and len(deltas) > 1:
                time.sleep(hold_seconds)
        self.wfile.write(b"data: [DONE]\n\n")

batch=json.loads((folder/'基线首次练习工具入参.json').read_bytes())

stems=[q['prompt'] for q in batch['questions']]
fraction_topic="同分母分数加减"
fraction_source="不用查资料"
continue_quote="只有这组都做对才直接讲下一个知识点"
fractions={
    "purpose":"exercise","practice_topic":fraction_topic,"source_mode":"skip","source_quote":fraction_source,"questions":[
        {"prompt":r"一盒牛奶，早上喝了这盒的 $\frac{2}{10}$，下午喝了 $\frac{5}{10}$，一共喝了多少？",
         "options":[r"$\frac{7}{10}$",r"$\frac{5}{10}$",r"$\frac{7}{20}$",r"$\frac{3}{10}$"]},
        {"prompt":r"$$\frac{5}{8} - \frac{2}{8} = ? （直接在框里写分数）","options":[],"allow_free_text":True},
        {"prompt":r"$$\frac{7}{9} - \frac{4}{9} = ?",
         "options":[r"$\frac{3}{9}$",r"$\frac{3}{18}$",r"$\frac{4}{9}$",r"$\frac{11}{9}$"]},
        {"prompt":"爸爸把一个蛋糕平均分成 9 份，吃了其中 4 份，剩下的部分用哪个算式来解？",
         "options":[r"$1-\frac{4}{9}$",r"$1+\frac{4}{9}$",r"$\frac{4}{9}-\frac{1}{9}$",r"$\frac{4}{9}+\frac{1}{9}$"]},
    ],
}
found=json.loads((folder/'recorded-found-card.json').read_text(encoding='utf-8'))
counts={}
lock=threading.Lock()
class Handler(StreamHandler):
    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        mode=(folder/'case').read_text().strip()
        messages=data['messages']
        system="\n".join(str(m["content"]) for m in messages if m["role"] == "system")
        tools={i['function']['name'] for i in data.get('tools',[])}
        print('fixture', mode, 'with tools' if tools else 'without tools', 'exercise tool available' if 'ask_user' in tools else '',flush=True)
        def reply(text):
            return self.reply(data,deltas=[{'content':text if isinstance(text,str) else json.dumps(text,ensure_ascii=False)}])
        if "This turn is a submitted exercise card." in system:
            _, marker, content = system.partition('\n\n{"questions":')
            assert marker
            receipt, _ = json.JSONDecoder().raw_decode('{"questions":' + content)
            submitted=receipt["submissions"]
            questions=receipt["questions"]
            assert [q["id"] for q in questions] == [a["questionId"] for a in submitted]
            if mode == "found":
                assert len(questions) == 1 and "液体" in questions[0]["prompt"]
                keys=["0.8 g/cm³"]
                reasons=["你选 B 正确。56 g ÷ 70 cm³ = 0.8 g/cm³。"]
            elif mode.startswith("fraction"):
                assert len(questions) == 4 and all(actual["prompt"] == expected["prompt"]
                    for actual, expected in zip(questions,fractions["questions"]))
                assert submitted[0]["text"] == r"$\frac{7}{10}$"
                assert submitted[2]["text"] == (r"$\frac{3}{18}$" if mode == "fraction-mixed" else r"$\frac{3}{9}$")
                assert submitted[3]["text"] == r"$1-\frac{4}{9}$"
                assert submitted[1]["text"] == ("" if mode == "fraction-mixed" else "3/8")
                keys=[r"$\frac{7}{10}$",r"$\frac{3}{8}$",r"$\frac{3}{9}$",r"$1-\frac{4}{9}=\frac{5}{9}$"]
                reasons=["同分母分数相加，分母不变。","分子相减，5−2=3。","7−4=3，分母仍为9。","把整个蛋糕看成1。"]
            else:
                keys=[a["text"] or "参考答案" for a in submitted]
                reasons=["按题意核对。"]*len(keys)
            output={"grades":[{"question_id":answer["questionId"],"correct_answer":key,
                "result":"incorrect" if mode == "fraction-mixed" and index == 2 else "correct","reason":reasons[index]}
                for index,(answer,key) in enumerate(zip(submitted,keys))],
                "continue_quote":continue_quote if mode.startswith("fraction") else "",
                "next_lesson":"把一盒苹果看成一个整体，再求其中的几分之一。" if mode.startswith("fraction") else ""}
            return reply(output)
        if '独立核对学生希望谁来作答' in system:
            evidence=json.loads(messages[-1]['content'])
            print('verify quoted request',mode,flush=True)
            return reply({"practice": mode == "fraction-no-agreement"
                and "最后答案留给我自己填" in evidence["request"] and evidence["quoted_request"] in evidence["request"]})
        if '每道都符合才输出' in system:
            return reply({"matches": True})
        if mode == "found" and ('判断学生这一轮是否主动要求' in system or '判断学生这一轮要怎样学习' in system):
            intent={"action":"practice","source_mode":"selected","source_quote":"从这张纸上挑那道现成的液体密度四选一",
                    "topic":"液体密度","topic_quote":"液体密度","single_card":True,"strict_originals":True,"anchor":""}
            return reply({"choice":0,"required":False,"visual_intent":"none","experiment":0,"practice":intent}
                         if '"choice"' in system or '"visual_intent"' in system else intent)
        if mode.startswith("fraction") and ('判断学生这一轮是否主动要求' in system or '判断学生这一轮要怎样学习' in system):
            intent={"action":"none"} if mode == "fraction-no-agreement" else {
                "action":"practice","source_mode":"skip","source_quote":fraction_source,"topic":fraction_topic,
                "topic_quote":fraction_topic,"single_card":False,"anchor":"","lesson_count_quote":"四道题"}
            return reply({"choice":0,"required":False,"visual_intent":"none","experiment":0,"practice":intent}
                         if '"choice"' in system or '"visual_intent"' in system else intent)
        if mode == "found" and (folder/'grade-selected.txt').exists():
            return reply("你选 B 正确。56 g ÷ 70 cm³ = 0.8 g/cm³。")
        if 'visual_intent' in system or '判断学生这一轮是否主动要求' in system:
            return reply({"choice":0,"required":False,"visual_intent":"none"})
        if '审图员' in system:
            inputs=json.loads(messages[-1]['content'])
            stem=inputs['drawing_task'];idx=next(i for i,q in enumerate(stems) if q in stem or stem in q)
            audit=inputs.get('figure',{})
            given=audit.get('givens',{}) if isinstance(audit,dict) else {}
            points=given.get('points',[])
            expected=json.loads(batch['questions'][idx]['diagram_specification'])['givens']
            actual={row[0]:[float(v) for v in row[1:]] for row in points}
            wanted={row[0]:row[1:] for row in expected['points']}
            node_match=set(actual)==set(wanted) and all(
                all(abs(value-other)<0.001 for value,other in zip(actual[label],wanted[label])) for label in wanted
            )
            marks=audit.get('marks',{})
            marks=marks if isinstance(marks,dict) else {}
            groups={}
            for key in marks:
                kind=key.partition(':')[0]
                groups.setdefault(kind,[]).append(key)
            with lock:
                count=counts.setdefault(mode,[0]*3)
                count[idx]+=1
                fail=not node_match or idx==1 and mode=='always'
                print('audit',idx+1,count[idx],not fail,'matching_points',node_match,'mark_types',sorted(groups),flush=True)
            time.sleep(1 if idx!=1 else 2)
            if fail:
                return reply({'approved':False,'issues':['按题干核对 A、B 的坐标与实际连线。'],'checks':[]})
            evidence=[{'kind':kind,'relation':relation,'marks':keys} for kind,keys in groups.items()
                      if (relation:={'circle':'已知点的位置','point':'已知点的位置','text':'题干点名与坐标轴',
                                     'line':'从原点连接已知点','path':'从原点连接已知点',
                                     'polyline':'实画连线'}.get(kind))]
            verdict={'approved':True,'issues':[],'checks':['坐标和点名分别对应本题已知内容。'],
                     'single_static':True,'required_outlines':[],'mark_checks':evidence}
            return reply(verdict)
        if '画一张静态教学示意图' in system:
            request=messages[-1]['content']
            idx=next((i for i in range(len(stems)) if f'第{i+1}题' in str(request)),None)
            if idx is None or mode=='always' and idx==1:return reply({'unsupported':True})
            native=json.loads(batch['questions'][idx]['diagram_specification'])
            return reply({'visualizer':'svg','title':f'第{idx+1}题的已知点',
                          'description':'按题干标出原点与已知点。','payload':native})
        if 'ask_user' in tools:
            history=[m for m in messages if m['role']=='tool']
            if not history or not any('答案' in str(m.get('content','')) and '收到' in str(m.get('content','')) for m in history):
                if history and mode != "found":
                    return reply('题卡已处理。')
                if mode == "found":
                    args = dict(found, source_mode="selected", strict_originals=True,
                                source_quote="从这张纸上挑那道现成的液体密度四选一")
                elif mode.startswith("fraction"):
                    args = dict(fractions)
                    if mode == "fraction-no-agreement":
                        args.update(practice_quote="最后答案留给我自己填", practice_topic_quote=fraction_topic)
                else:
                    args=json.loads(json.dumps(batch))
                if mode in ('once','always'):
                    spec=json.loads(args['questions'][1]['diagram_specification']);spec['givens']['points'][1][2]=2
                    args['questions'][1]['diagram_specification']=json.dumps(spec,ensure_ascii=False)
                call={'index':0,'id':'qa-exercise-batch','type':'function','function':{'name':'ask_user','arguments':json.dumps(args,ensure_ascii=False)}}
                print('exercise call',flush=True)
                return self.reply(data,deltas=[{'tool_calls':[call]}])
        return reply('收到，已按学生提交的项目完成本次反馈。')

ThreadingHTTPServer(('127.0.0.1',int(os.environ['QA_PORT'])),Handler).serve_forever()
