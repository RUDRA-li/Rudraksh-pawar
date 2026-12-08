const $=id=>document.getElementById(id);
async function post(url,data={}){const r=await fetch(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});const j=await r.json();if(!r.ok)throw new Error(j.error||"Request failed");return j}
async function save(){await post("/api/config",{thread_id:$("thread").value,locked_name:$("name").value,interval:$("interval").value})}
$("login").onclick=async()=>{const token=$("session").value.trim();if(!token){$("loginmsg").textContent="Enter a session ID.";return}try{const r=await post("/api/login",{sessionid:token});$("loginmsg").textContent="Connected as @"+r.account;$("session").value="";refresh()}catch(e){$("loginmsg").textContent=e.message}finally{$("session").value=""}};
$("logout").onclick=async()=>{await post("/api/logout");$("loginmsg").textContent="Disconnected.";refresh()};
$("start").onclick=async()=>{try{await save();await post("/api/start");refresh()}catch(e){alert(e.message)}};
$("stop").onclick=async()=>{await post("/api/stop");refresh()};
["thread","name","interval"].forEach(id=>$(id).addEventListener("change",()=>save().catch(e=>alert(e.message))));
async function refresh(){try{const s=await(await fetch("/api/state")).json();$("status").textContent=s.running?"ON":(s.connected?"READY":"OFF");$("account").textContent=s.account;$("current").value=s.current_name;$("logs").textContent=s.logs.length?s.logs.map(x=>`[${x.time}] ${x.level}: ${x.message}`).join("\n"):"Waiting for activity…";$("logs").scrollTop=$("logs").scrollHeight;if(s.thread_id)$("thread").value=s.thread_id;if(s.locked_name)$("name").value=s.locked_name;$("interval").value=s.interval}catch(e){}}
refresh();setInterval(refresh,2000);
