#!/bin/bash
# ai cloud control: sets up the always-on Start/Stop/Status address for the cloud box (AWS Lambda + Function URL).
# Run it in AWS CloudShell (the >_ icon at the top of the AWS console), signed in as yourself:
#   bash setup-control.sh
# Safe to run again: it updates the code and keeps the secret. Prints your two links at the end; keep them private.
set -euo pipefail
R=us-east-2
I=i-02055be6784074f71
PAGE=https://ai-remote-trial.example-tailnet.ts.net:8443/
FN=ai-cloud-control
ACC=$(aws sts get-caller-identity --query Account --output text)
cd "$(mktemp -d)"
cat > lambda_function.py <<'PY'
"""ai cloud control (Rohit, 2026-11-13): one always-on address for the cloud box: a home-screen page that starts it with
one tap, shows what it costs, and opens ai cloud when it is ready. AWS Lambda behind a Function URL; every call needs
the secret token (?t=).

Actions (?a=): go (default: the page, and it starts the box), panel (the page, no start), status (JSON), start, stop.
Cost: one Cost Explorer call at most every 12 hours (each costs a cent), kept in Parameter Store: this month's usage before credits, and the credits
used since CREDITS_SINCE, so credits left = CREDITS - used. Sessions come from EC2 itself: the last start (LaunchTime)
and the stop time AWS writes into StateTransitionReason."""
import datetime
import hmac
import json
import os
import re
import time

import boto3

REGION = os.environ.get("REGION", "us-east-2")
INSTANCE = os.environ["INSTANCE_ID"]
TOKEN = os.environ["TOKEN"]
PAGE = os.environ.get("PAGE_URL", "")
CREDITS = float(os.environ.get("CREDITS") or 0)  # the credits AWS gave (USD)
CREDITS_SINCE = os.environ.get("CREDITS_SINCE", "2026-11-01")
RATES = {"c7i.2xlarge": 0.357, "m7i.xlarge": 0.2016, "m7i-flex.large": 0.0958, "c7i.4xlarge": 0.714}  # USD/hour
DISK_MONTH = 3.2  # 40 GB gp3, per month, while it exists
ec2 = boto3.client("ec2", region_name=REGION)
_cost = {"at": 0.0, "month": None, "credits_used": None, "error": None}


CACHE_PARAM = os.environ.get("CACHE_PARAM", "/ai-cloud/cost-cache")
CACHE_HOURS = 12  # Cost Explorer charges a cent a call and AWS's own figures move only a few times a day


def costs():
    """This month's usage (before credits) and the credits used since CREDITS_SINCE, from ONE Cost Explorer call at most
    every 12 hours. The answer is kept in Parameter Store (free), because a Lambda forgets its memory between cold
    starts: with memory only, every cold page load asked again (2026-11-13: $0.12 of calls on the first day)."""
    if time.time() - _cost["at"] < CACHE_HOURS * 3600:
        return _cost
    ssm = boto3.client("ssm", region_name=REGION)
    try:
        kept = json.loads(ssm.get_parameter(Name=CACHE_PARAM)["Parameter"]["Value"])
        if time.time() - float(kept.get("at") or 0) < CACHE_HOURS * 3600:
            _cost.update(kept)
            return _cost
    except Exception:
        pass  # no cache yet, or no permission for it: ask Cost Explorer
    _cost["at"] = time.time()
    try:
        ce = boto3.client("ce", region_name="us-east-1")
        end = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()
        month_start = datetime.date.today().replace(day=1).isoformat()
        got = ce.get_cost_and_usage(TimePeriod={"Start": min(CREDITS_SINCE, month_start), "End": end},
                                    Granularity="MONTHLY", Metrics=["UnblendedCost"],
                                    GroupBy=[{"Type": "DIMENSION", "Key": "RECORD_TYPE"}])
        month, credits = 0.0, 0.0
        for period in got["ResultsByTime"]:
            this_month = period["TimePeriod"]["Start"] >= month_start
            for g in period.get("Groups", []):
                amount = float(g["Metrics"]["UnblendedCost"]["Amount"])
                kind = g["Keys"][0]
                if kind == "Credit":
                    credits += -amount
                elif kind not in ("Refund",) and this_month:
                    month += amount
        _cost.update(month=round(month, 2), credits_used=round(credits, 2), error=None)
        try:
            ssm.put_parameter(Name=CACHE_PARAM, Value=json.dumps(_cost), Type="String", Overwrite=True)
        except Exception:
            pass
    except Exception as exc:  # Cost Explorer can take a day to switch on for a new account
        _cost["error"] = str(exc)[:160]
    return _cost


def status():
    i = ec2.describe_instances(InstanceIds=[INSTANCE])["Reservations"][0]["Instances"][0]
    state, kind = i["State"]["Name"], i["InstanceType"]
    rate = RATES.get(kind)
    started = i["LaunchTime"].timestamp()  # the last start, kept while it is stopped too
    up = int(time.time() - started) if state == "running" else None
    last = None  # the session before: last start to the stop AWS noted ("User initiated (2026-11-13 22:40:01 GMT)")
    m = re.search(r"\((\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) GMT\)", i.get("StateTransitionReason") or "")
    if state == "stopped" and m:
        stopped = datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(
            tzinfo=datetime.timezone.utc).timestamp()
        if stopped > started:
            secs = int(stopped - started)
            last = {"seconds": secs, "cost": round(secs / 3600 * rate, 2) if rate else None, "stopped_at": int(stopped)}
    c = costs()
    return {"state": state, "type": kind, "rate": rate, "up_seconds": up, "started_at": int(started), "last": last,
            "session_cost": round(up / 3600 * rate, 2) if up and rate else 0.0, "disk_month": DISK_MONTH,
            "month_cost": c["month"], "credits": CREDITS or None,
            "credits_left": round(CREDITS - c["credits_used"], 2) if CREDITS and c["credits_used"] is not None else None,
            "cost_at": int(c["at"]) or None, "cost_error": c["error"], "page": PAGE, "at": int(time.time())}


PAGE_HTML = r"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#0a1633">
<title>ai cloud</title><style>
:root{--ink:#eaf3ff;--soft:#a9c3ea;--line:rgba(127,214,255,.22);--card:rgba(10,22,51,.55);--cyan:#7fd6ff;--good:#6ff0c2;--warn:#ffb3c7}
*{box-sizing:border-box}body{margin:0;min-height:100vh;color:var(--ink);font:500 16px system-ui,-apple-system,sans-serif;
background:radial-gradient(120% 60% at 80% 0%,rgba(159,216,255,.25),transparent 60%),linear-gradient(#0a1633,#14306b 55%,#2459b8);
display:flex;justify-content:center;padding:max(28px,env(safe-area-inset-top)) 16px 170px;position:relative;overflow-x:hidden}
.cloud{position:fixed;left:-10%;right:-10%;bottom:-6px;height:150px;pointer-events:none;
background:radial-gradient(60px 46px at 12% 60%,#dcecff 98%,transparent),radial-gradient(90px 70px at 32% 52%,#dcecff 98%,transparent),
radial-gradient(70px 54px at 52% 64%,#dcecff 98%,transparent),radial-gradient(100px 80px at 74% 55%,#dcecff 98%,transparent),
radial-gradient(60px 46px at 94% 66%,#dcecff 98%,transparent);opacity:.16;animation:drift 40s linear infinite alternate}
@keyframes drift{to{transform:translateX(6%)}}
.w{width:100%;max-width:420px;position:relative}
.head{display:flex;align-items:center;gap:12px;margin-bottom:22px}.logo{width:44px;height:44px;border-radius:13px;display:flex;align-items:center;justify-content:center;
background:linear-gradient(#14306b,#2459b8);border:1px solid var(--line);font:800 16px ui-monospace,monospace;color:#fff;white-space:nowrap;letter-spacing:-.04em}
.logo b{color:var(--cyan)}h1{margin:0;font:700 24px system-ui;letter-spacing:-.01em}.sub{color:var(--soft);font-size:13px}
.state{display:flex;align-items:center;gap:12px;padding:18px;border-radius:20px;background:var(--card);border:1px solid var(--line);
backdrop-filter:blur(14px);margin-bottom:12px}.dot{width:12px;height:12px;border-radius:50%;background:#7a8aa8;flex-shrink:0}
.on .dot{background:var(--good);box-shadow:0 0 14px var(--good)}.busy .dot{background:var(--cyan);box-shadow:0 0 14px var(--cyan);
animation:pulse 1.1s infinite}@keyframes pulse{50%{opacity:.35}}.st{font:700 19px system-ui}.sd{color:var(--soft);font-size:13px;margin-top:2px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.card{padding:15px;border-radius:18px;background:var(--card);
border:1px solid var(--line);backdrop-filter:blur(14px);min-height:92px}.k{color:var(--soft);font-size:12px;letter-spacing:.03em;
text-transform:uppercase}.v{font:700 24px system-ui;margin-top:6px;font-variant-numeric:tabular-nums}.n{color:var(--soft);font-size:12px;margin-top:3px}
.wide{grid-column:1/-1}.bar{height:6px;border-radius:9px;background:rgba(255,255,255,.12);margin-top:10px;overflow:hidden}
.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--cyan),var(--good));border-radius:9px}
.btns{display:flex;gap:10px;margin-top:16px}.btns button{flex:1;padding:15px;border-radius:16px;border:0;
font:700 16px system-ui;cursor:pointer}.go{background:var(--cyan);color:#06213f}.stop{background:rgba(255,255,255,.1);color:var(--ink);
border:1px solid var(--line)!important}button:disabled{opacity:.4}.note{color:var(--soft);font-size:12px;text-align:center;margin-top:14px}
</style></head><body><div class="cloud"></div><div class="w">
<div class="head"><div class="logo">&gt;<b>_</b></div><div><h1>ai cloud</h1><div class="sub" id="type">…</div></div></div>
<div class="state busy" id="stbox"><div class="dot"></div><div><div class="st" id="st">Checking…</div><div class="sd" id="sd"></div></div></div>
<div class="grid">
<div class="card"><div class="k" id="sk">This session</div><div class="v" id="sv">–</div><div class="n" id="sn"></div></div>
<div class="card"><div class="k">This month</div><div class="v" id="mv">–</div><div class="n" id="mn"></div></div>
<div class="card wide"><div class="k">Credits left</div><div class="v" id="cv">–</div><div class="bar"><i id="cb" style="width:0"></i></div><div class="n" id="cn"></div></div>
</div>
<div class="btns"><button class="stop" id="stopb">Stop</button><button class="go" id="gob">Open ai</button></div>
<div class="note" id="note"></div></div>
<script>
const P=new URLSearchParams(location.search),T=P.get("t"),AUTO=(P.get("a")||"go")==="go",PAGE=__PAGE__;
let ready=0,started=false,d=null,stay=false;
const $=id=>document.getElementById(id),money=x=>x==null?"–":"$"+Number(x).toFixed(2);
const dur=s=>{s=Math.max(0,s|0);const h=s/3600|0,m=(s%3600)/60|0;return h?h+"h "+m+"m":m+"m"};
const ago=t=>{const s=Date.now()/1000-t;return s<3600?Math.round(s/60)+" min ago":s<86400?Math.round(s/3600)+" h ago":Math.round(s/86400)+" days ago"};
async function call(a){const r=await fetch("?"+new URLSearchParams({t:T,a}),{cache:"no-store"});return r.json()}
function draw(){if(!d)return;const box=$("stbox");$("type").textContent=d.type+" · $"+(d.rate||0).toFixed(2)+"/hour while on";
 box.className="state"+(d.state==="running"?(ready&&Date.now()-ready<40000?" busy":" on"):d.state==="stopped"?"":" busy");
 const words={running:"Running",stopped:"Off",pending:"Starting…",stopping:"Stopping…"};$("st").textContent=words[d.state]||d.state;
 if(d.state==="running"){const left=ready?Math.max(0,40-((Date.now()-ready)/1000|0)):0;
  $("sd").textContent=left?"ai is waking up… "+left+"s":"ai cloud is ready";
  $("sk").textContent="This session";$("sv").textContent=money(d.session_cost);$("sn").textContent="on for "+dur(d.up_seconds+(Date.now()/1000-d.at));}
 else{$("sd").textContent=d.state==="stopped"?"Not costing anything but its disk (about $"+d.disk_month.toFixed(2)+"/month)":"";
  $("sk").textContent="Last session";$("sv").textContent=d.last?money(d.last.cost):"–";
  $("sn").textContent=d.last?dur(d.last.seconds)+" · ended "+ago(d.last.stopped_at):"";}
 $("mv").textContent=money(d.month_cost);$("mn").textContent=d.cost_error?"AWS cost data not ready yet":"AWS counts up to a day late";
 $("cv").textContent=d.credits_left==null?"–":money(d.credits_left)+(d.credits?" of "+money(d.credits):"");
 $("cb").style.width=d.credits_left!=null&&d.credits?Math.max(2,100*d.credits_left/d.credits)+"%":"0";
 $("cn").textContent=d.credits_left==null?"":"AWS uses these before your card";
 const on=d.state==="running"||d.state==="pending";$("stopb").disabled=!on;
 $("gob").textContent=on?"Open ai":"Start";$("note").textContent=stay?"Staying here. Tap Open ai when you want it.":"";}
async function tick(){try{d=await call("status");
 if(AUTO&&!started&&d.state==="stopped"){started=true;d=await call("start");}
 if(d.state==="running"&&!ready&&(started||d.up_seconds<45))ready=Date.now()-1000*Math.min(40,(d.up_seconds||0));
 if(d.state==="running"&&!ready)ready=1;
 draw();
 if(AUTO&&!stay&&started&&d.state==="running"&&Date.now()-ready>=40000){location.href=PAGE;return}}
 catch(e){$("sd").textContent="Couldn't reach AWS, trying again…"}
 setTimeout(tick,d&&(d.state==="running"&&(!ready||Date.now()-ready>40000))&&!started?20000:3000)}
$("gob").onclick=async()=>{if(d&&(d.state==="running")){location.href=PAGE;return}started=true;stay=false;d=await call("start");draw()};
$("stopb").onclick=async()=>{if(!confirm("Stop ai cloud now? Any job running on it stops too."))return;stay=true;d=await call("stop");draw()};
document.body.addEventListener("touchstart",()=>{if(AUTO&&started)stay=true},{once:true});
tick();setInterval(draw,1000);
</script></body></html>"""


def lambda_handler(event, context):
    q = event.get("queryStringParameters") or {}
    if not hmac.compare_digest(str(q.get("t") or ""), TOKEN):
        return {"statusCode": 403, "body": "no"}
    action = q.get("a") or "go"
    try:
        if action in ("go", "panel"):
            return {"statusCode": 200, "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"},
                    "body": PAGE_HTML.replace("__PAGE__", json.dumps(PAGE))}
        if action == "start":
            st = ec2.describe_instances(InstanceIds=[INSTANCE])["Reservations"][0]["Instances"][0]["State"]["Name"]
            if st == "stopped":
                ec2.start_instances(InstanceIds=[INSTANCE])
        elif action == "stop":
            ec2.stop_instances(InstanceIds=[INSTANCE])
        return {"statusCode": 200, "headers": {"Content-Type": "application/json", "Cache-Control": "no-store"},
                "body": json.dumps(status())}
    except Exception as exc:
        return {"statusCode": 500, "headers": {"Content-Type": "application/json"}, "body": json.dumps({"error": str(exc)[:300]})}
PY
zip -q fn.zip lambda_function.py
if ! aws iam get-role --role-name $FN >/dev/null 2>&1; then
  aws iam create-role --role-name $FN --assume-role-policy-document \
    '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}' >/dev/null
  aws iam attach-role-policy --role-name $FN --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
  echo "role made; waiting for AWS to see it…"; sleep 12
fi
aws iam put-role-policy --role-name $FN --policy-name box --policy-document "{\"Version\":\"2012-10-17\",\"Statement\":[
 {\"Effect\":\"Allow\",\"Action\":\"ec2:DescribeInstances\",\"Resource\":\"*\"},
 {\"Effect\":\"Allow\",\"Action\":[\"ec2:StartInstances\",\"ec2:StopInstances\"],\"Resource\":\"arn:aws:ec2:$R:$ACC:instance/$I\"},
 {\"Effect\":\"Allow\",\"Action\":\"ce:GetCostAndUsage\",\"Resource\":\"*\"},
 {\"Effect\":\"Allow\",\"Action\":[\"ssm:GetParameter\",\"ssm:PutParameter\"],\"Resource\":\"arn:aws:ssm:$R:$ACC:parameter/ai-cloud/cost-cache\"}]}"
if aws lambda get-function --function-name $FN --region $R >/dev/null 2>&1; then
  TOKEN=$(aws lambda get-function-configuration --function-name $FN --region $R --query Environment.Variables.TOKEN --output text)
  aws lambda update-function-code --function-name $FN --zip-file fileb://fn.zip --region $R >/dev/null
  aws lambda wait function-updated-v2 --function-name $FN --region $R
  # the settings too (credits, the page link), keeping the same secret: before 2026-11-14 a re-run changed only the code
  aws lambda update-function-configuration --function-name $FN --region $R \
    --environment "Variables={INSTANCE_ID=$I,TOKEN=$TOKEN,REGION=$R,PAGE_URL=$PAGE,CREDITS=140,CREDITS_SINCE=2026-11-01}" >/dev/null
  aws lambda wait function-updated-v2 --function-name $FN --region $R
  echo "code and settings updated"
else
  TOKEN=$(openssl rand -hex 16)
  aws lambda create-function --function-name $FN --runtime python3.12 --handler lambda_function.lambda_handler \
    --zip-file fileb://fn.zip --role arn:aws:iam::$ACC:role/$FN --timeout 15 --region $R \
    --environment "Variables={INSTANCE_ID=$I,TOKEN=$TOKEN,REGION=$R,PAGE_URL=$PAGE,CREDITS=140,CREDITS_SINCE=2026-11-01}" >/dev/null
  aws lambda wait function-active-v2 --function-name $FN --region $R
  aws lambda create-function-url-config --function-name $FN --auth-type NONE --region $R >/dev/null
  aws lambda add-permission --function-name $FN --statement-id url --action lambda:InvokeFunctionUrl \
    --principal "*" --function-url-auth-type NONE --region $R >/dev/null
  aws lambda add-permission --function-name $FN --statement-id invoke --action lambda:InvokeFunction \
    --principal "*" --region $R >/dev/null 2>&1 || true
  echo "function made"
fi
URL=$(aws lambda get-function-url-config --function-name $FN --region $R --query FunctionUrl --output text)
sleep 3
echo
echo "check (should say 'no'): $(curl -s "$URL")"
echo "check (should show the box's state): $(curl -s "${URL}?t=$TOKEN&a=status" | head -c 120)"
echo
echo "==== keep these private (they start your box) ===="
echo "One-tap Start (add to home screen): ${URL}?t=$TOKEN&a=go"
echo "Just look, no start:                ${URL}?t=$TOKEN&a=panel"
