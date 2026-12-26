"use strict";
const $ = id => document.getElementById(id);
const cities = {Bengaluru:[12.968014,77.587095],Chennai:[13.068929,80.274671],
  Delhi:[28.622484,77.214566],Hyderabad:[17.389227,78.48036],
  Mumbai:[19.058968,72.878222],Pune:[18.51159,73.874473]};
const diets = {veg:"Vegetarian",jain:"Jain",eggetarian:"Eggetarian",nonveg:"Non-veg"};
const paths = {
  bag:"M4 7h16l1 14H3L4 7M8 10V6a4 4 0 018 0v4",
  user:"M4 21a8 8 0 0116 0M16 7a4 4 0 11-8 0 4 4 0 018 0",
  pin:"M12 22Q4 14 4 10a8 8 0 1116 0Q20 14 12 22M15 10a3 3 0 11-6 0 3 3 0 016 0",
  tune:"M3 7h18M3 17h18M8 4v6m8 4v6",plus:"M4 12h16M12 4v16",arrow:"M3 12h18M14 5l7 7-7 7"
};
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  const p = document.createElementNS(svg.namespaceURI,"path");
  svg.setAttribute("viewBox","0 0 24 24");
  p.setAttribute("stroke","currentColor");
  p.setAttribute("stroke-width","1.8");
  p.setAttribute("fill","none");
  p.setAttribute("d",paths[name]);
  svg.append(p);
  return svg;
}
document.querySelectorAll("[data-icon]").forEach(el=>el.append(icon(el.dataset.icon)));
function add(parent,tag,text="",cls="") {
  const el = document.createElement(tag);
  el.className=cls;
  el.textContent=text;
  parent.append(el);
  return el;
}
const money = n=> "₹"+(n/100).toLocaleString("en-IN",{maximumFractionDigits:2});
const defaults = ()=>({city:"Bengaluru",diet:"veg",allergens:[],budget:500});
let profile=defaults(), token="", member=false, busy=false, mode, limit=null;
let chat=crypto.randomUUID(), turn="", ready=false, cart=null;
const names=new Map();
const welcome=$("welcome");
const usual=$("usual"); // Keep the reference while the welcome panel is detached.
const say=(text,cls="")=>add($("log"),"div",text,"bubble "+cls);
function refresh() {
  usual.hidden=!member;
  usual.disabled=busy;
  $("city").textContent=profile.city;
  $("diet").textContent=diets[profile.diet];
  $("user").textContent=member?"Account":"Sign in";
  $("account").setAttribute("aria-label",$("user").textContent);
  $("cap").textContent=limit?money(limit)+" limit":"₹ Set limit";
  $("summary").textContent=[diets[profile.diet],"₹"+profile.budget+" budget",
    ...profile.allergens.map(a=>"No "+a.replace("_"," "))].join(" · ");
  const list=$("contents");
  list.replaceChildren();
  let count=0;
  for (const [id,n] of Object.entries(cart?.quantities||{})) {
    count+=n;
    const row=add(list,"div","","line");
    add(row,"b",n+" × "+(names.get(id)||id));
  }
  if (!count) {
    const empty=add(list,"div","","empty");
    empty.append(icon("bag"));
    add(empty,"b","Your cart is empty");
    add(empty,"p","Pick a dish in chat and it will appear here.");
  } else if (cart.blocked_reason) add(list,"p","Cart needs review. Check your preferences.");
  else if (!ready && turn) add(list,"p","Use New search to return to cart review.");
  $("total").textContent=cart?.totals?money(cart.totals.subtotal_paise):count?"—":"₹0";
  $("count").textContent=count;
  $("items").textContent=count===1?"1 item":count+" items";
  $("checkout").disabled=busy||(!ready && !!turn)||!count||!!cart.blocked_reason;
  for(const id of ["text","reset","account","location","prefs","edit","cap","send"]) $(id).disabled=busy;
}
let budgetFor="";
function reset() {
  budgetFor="";
  stopTracking();
  turn="";
  ready=false;
  $("log").replaceChildren(welcome);
  $("text").value="";
  refresh();
}
function forget() {
  token=""; member=false; cart=null; limit=null; profile=defaults();
  names.clear(); chat=crypto.randomUUID(); reset();
}
async function api(path,body,method=body?"POST":"GET") {
  const headers={};
  if(token) headers.Authorization="Bearer "+token;
  if(body) headers["Content-Type"]="application/json";
  const res=await fetch("/api/"+path,{method,headers,body:JSON.stringify(body),
    redirect:"error",cache:"no-store",signal:AbortSignal.timeout(60000)});
  if (!res.ok) {
    if(res.status===401 && token) forget();
    throw new Error(String(res.status));
  }
  if(path==="genie/chat") return res;
  if(res.status!==204) return res.json();
}
function problem(e) {
  if (e.message==="501") return "Preview only. Start the commerce server to use chat.";
  if (e.name==="TimeoutError") return "Timed out. Check your order before trying again.";
  return ({"401":"Sign in again or check your credentials.","409":"This request conflicts with existing data.",
    "422":"Check the fields and try again.","429":"Too many attempts. Please wait a minute.",
    "503":"Search is currently unavailable."})[e.message]||"Could not verify the result. Check your cart and order status before retrying.";
}
function button(label,value) {
  const b=add($("log"),"button",label,"action");
  b.onclick=()=>send(value);
}
const stages=[
  ["PLACED","Order placed"],["ACCEPTED","Restaurant accepted"],
  ["PREPARING","Preparing your food"],["OUT_FOR_DELIVERY","Out for delivery"],
  ["DELIVERED","Delivered"]
];
let tracking=null;
function stopTracking() {
  if(!tracking) return;
  tracking.controller.abort();
  tracking.card.remove();
  tracking=null;
}
function paintOrder(view,stage) {
  const index=stages.findIndex(([key])=>key===stage);
  if(index<0 && stage!=="CANCELLED") throw new Error("Unknown stage");
  view.title.textContent=index<0?"Order cancelled":stages[index][1];
  view.caption.textContent=index<0?"Cancelled":index===4?"Complete":"Live · "+(index+1)+" of 5";
  view.steps.hidden=index<0;
  Array.from(view.steps.children).forEach((step,i)=>step.classList.toggle("done",i<=index));
  if(index<0 || index>=2) view.cancel.hidden=true;
  if(index<0 || index===4) view.check.hidden=true;
}
async function followOrder(id,stage) {
  stopTracking();
  const card=add($("log"),"section","","delivery");
  const header=add(card,"div","","delivery-head");
  const title=add(header,"strong"), caption=add(header,"small");
  title.setAttribute("role","status");
  const steps=add(card,"div","","delivery-steps");
  steps.setAttribute("aria-hidden","true");
  stages.forEach(()=>add(steps,"span"));
  const check=add(card,"button","Track order","action");
  const cancel=add(card,"button","Cancel order","action");
  check.onclick=()=>send("track order");
  cancel.onclick=()=>send("cancel order");
  const controller=new AbortController();
  const view={card,title,caption,steps,check,cancel,controller,id};
  tracking=view;
  paintOrder(view,stage);
  if(check.hidden) return;
  try {
    const res=await fetch("/api/genie/orders/"+encodeURIComponent(id)+"/events",{
      headers:{Authorization:"Bearer "+token,Accept:"text/event-stream"},
      signal:controller.signal,cache:"no-store",redirect:"error"
    });
    if(!res.ok) throw new Error("Tracking unavailable");
    for await(const {event,data} of frames(res)) {
      if(tracking!==view) return;
      if(event!=="status") throw new Error("Tracking paused");
      paintOrder(view,data.status);
    }
    if(!check.hidden) throw new Error("Tracking interrupted");
  } catch {
    controller.abort();
    if(tracking===view) caption.textContent="Paused · tap Track order";
  }
}
function reply(r) {
  turn=r.needs_search ? null : r.turn;
  ready=!!r.cart && !!turn;
  say(r.message);
  if (!turn) return;
  if(r.offer_alternatives) {
    button("Show alternatives","yes");
    button("No thanks","no");
    return;
  }
  r.options?.forEach((o,i)=>{
    names.set(o.id,o.name);
    button([i+1+". "+o.name,o.restaurant_name,money(o.price_paise),o.eta_minutes+" min","Spice "+o.spice_level].join(" · "),String(i+1));
  });
  if(r.quote) {
    const q=r.quote, lines=[];
    for(const d of q.deliveries) {
      lines.push(d.restaurant_name);
      for(const item of d.items) {
        names.set(item.dish_id,item.name);
        lines.push(item.quantity+" × "+item.name+" · "+money(item.line_paise));
      }
    }
    lines.push("Fees "+money(q.totals.fees_paise),"Total "+money(q.totals.total_paise)+" · "+q.eta_minutes+" min");
    say(lines.join("\n"));
    button("Yes, confirm "+money(q.totals.total_paise),"yes");
    button("No, decline","no");
  } else if(r.message.startsWith("Cancel your latest order")) {
    button("Yes, cancel order","yes"); button("Keep order","no");
  } else if(r.order_id && r.status) {
    if(tracking?.id===r.order_id && !tracking.controller.signal.aborted) {
      paintOrder(tracking,r.status);
      tracking.check.disabled=false;
      tracking.cancel.disabled=false;
    } else void followOrder(r.order_id,r.status);
  } else if(tracking && !r.options?.length && !r.cart) {
    tracking.check.disabled=false;
    tracking.cancel.disabled=false;
  }
}
async function* frames(res) {
  const reader=res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer="";
  while(true) {
    const {value,done}=await reader.read();
    if(done) break;
    buffer+=value;
    let end;
    while((end=/\r?\n\r?\n/.exec(buffer))) {
      const frame=buffer.slice(0,end.index);
      buffer=buffer.slice(end.index+end[0].length);
      const event=frame.match(/^event: *(.+)/m)?.[1];
      if(!event) continue;
      const data=JSON.parse(frame.match(/^data: *(.+)/m)[1]);
      yield {event,data};
    }
  }
}
async function stream(res,trace) {
  let final=null;
  for await(const {event,data} of frames(res)) {
      if(event==="tool") {
        trace.firstChild.textContent=data.label+" · "+data.state;
        add(trace,"div",data.tool+" · "+data.state);
        $("log").scrollTop=$("log").scrollHeight;
      } else if(event==="reply"&&!final) final=data;
      else throw new Error("stream");
  }
  if(!final) throw new Error("missing reply");
  trace.firstChild.textContent="Tool activity ("+(trace.childElementCount-1)+" events)";
  trace.open=false;
  reply(final);
  $("log").scrollTop=$("log").scrollHeight;
}
function search(text) {
  const filters={}, limits={};
  const prices = /\b(?:under|below|less\s+than)\s*(₹|rs\.?|inr)?\s*([+-]?[\d.,]+)/gi;
  const normalized=text.replace(
    /(?:₹|rs\.?|inr)?\s*([+-]?[\d.,]+)\s*(?:rupaye|rupees)?\s*se kam\b/gi,
    " under ₹$1"
  );
  for (const m of normalized.matchAll(prices)) {
    const after = normalized.slice(m.index + m[0].length);
    if (!m[1] && /^\s*(s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)\b/i.test(after)) continue;
    const raw = m[2].replace(/[,.]$/, "");
    const valid = /^(?:\d+|\d{1,3},\d{3}|\d{1,2},\d{2},\d{3})(?:\.\d{1,2})?$/;
    if (!valid.test(raw)) return null;
    const [rs, fraction = ""] = raw.replaceAll(",", "").split(".");
    const paise = Number(rs) * 100 + Number(fraction.padEnd(2, "0"));
    if (paise < 2 || paise > 100000000) return null;
    filters.max_unit_paise = Math.min(filters.max_unit_paise ?? paise, paise);
    limits.max_total_paise = filters.max_unit_paise - 1;
  }
  const eta = text.match(/\b(\d+)\s*(?:mins?|minutes?)\b/i);
  if(limit) limits.max_total_paise=Math.min(limit,limits.max_total_paise??limit);
  if(eta) filters.max_eta_minutes=limits.max_eta_minutes=Number(eta[1]);
  return {chat,action:"search",text,filters,limits};
}
function opening(text) {
  const words=text.toLowerCase().replace(/\s+/g," ").replace(/[\s!.,?।👋]+$/u,"");
  if(/^(hi+|hello+|hey+|namaste|namaskar|नमस्ते|good morning|good afternoon|good evening)( there| genie| twiggy genie)?$/.test(words)||text==="👋") {
    const hello=/^(nam|नम)/.test(words)?"Namaste!":"Hi!";
    if(turn) return {message:hello+" You can continue where you left off."};
    if(budgetFor) return {message:hello+" What’s your budget in rupees?"};
    if(Object.keys(cart?.quantities||{}).length)
      return {message:hello+" Your cart is saved. Review it or tell me what else you’d like."};
    return {message:hello+" What are you craving today?"};
  }
  if(/^(thanks|thank you|thank you so much|shukriya|dhanyavaad|धन्यवाद)$/.test(words))
    return {message:"You’re welcome!"};
  if(/^(help|what can you do|how does this work|how are you|kaise ho)$/.test(words))
    return {message:"I can find food, edit your cart and track simulated orders. Try “spicy veg under ₹300”."};
  // Leave real selections, quantity changes and confirmations to the server.
  if(turn) return {query:text};
  if(budgetFor) {
    if(/^(cancel|stop|no|nahi|never mind|nevermind)$/.test(words)) {
      budgetFor="";
      document.querySelectorAll(".suggestion").forEach(b=>b.disabled=true);
      return {message:"Okay, I’ve dropped that search. Your cart is unchanged."};
    }
    if(words==="checkout" && Object.keys(cart?.quantities||{}).length) {
      budgetFor="";
      return {query:text};
    }
    const match=words.match(/^(?:(?:around|under|below|max|up to|about|lagbhag) )?(?:₹|rs\.?|inr)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)(?: ?(?:rupees|rupaye|rs|se kam))?$/);
    if(!match) return {message:"What’s your limit in rupees? Try ₹300, or say cancel to start over."};
    const query=budgetFor+" under ₹"+match[1];
    if(search(query)===null) return {message:"Please enter a valid budget, like ₹300."};
    budgetFor="";
    return {query};
  }
  if(/^(?:i don['’]?t know,? |not sure,? )?(?:suggest something|surprise me|recommend something|i['’]?m hungry|anything|something|kuch suggest karo|bhook lagi hai|kuch bhi)$/.test(words))
    return {message:"What sounds good right now — something spicy, something light or a dessert?",
      choices:["Something spicy","Something light","Dessert"]};
  if(/^(?:i don['’]?t know|not sure|pata nahi)$/.test(words))
    return {message:"Let’s start with a flavour. What sounds good?",choices:["Something spicy","Something light","Dessert"]};
  if(/^(?:i['’]?m on a budget|on a budget|budget mein kuch|something cheap)$/.test(words) ||
      /(?:on a budget|budget friendly|budget-friendly|budget mein|saste mein)$/.test(words) &&
      !/[\d₹]/.test(words) && text.length<=440) {
    budgetFor=words.replace(/(?:,? but )?(?:i['’]?m )?on a budget$/,"").trim()||"Find food";
    return {message:"What’s your spending limit in rupees?",choices:["₹150","₹250","₹300"]};
  }
  return {query:text};
}
function localReply(text,result) {
  welcome.remove();
  $("text").value="";
  say(text,"mine");
  say(result.message);
  if(result.choices) {
    document.querySelectorAll(".suggestion").forEach(b=>b.disabled=true);
    for(const label of result.choices) {
      const choice=add($("log"),"button",label,"action suggestion");
      choice.onclick=()=>send(label);
    }
  }
  $("log").scrollTop=$("log").scrollHeight;
}
async function send(value) {
  const text=value.trim();
  if(!text||busy) return;
  const result=opening(text);
  if(result.message) {
    localReply(text,result);
    return;
  }
  const query=result.query;
  if (!turn && search(query) === null) {
    welcome.remove();
    say("Please check the amount. Try under ₹299.50.");
    return;
  }
  busy=true; ready=false;
  $("panel").classList.remove("open");
  welcome.remove();
  document.querySelectorAll(".action").forEach(b=>b.disabled=true);
  $("text").value="";
  say(text,"mine");
  const trace=add($("log"),"details");
  trace.open=true;
  add(trace,"summary","Working…");
  $("log").scrollTop=$("log").scrollHeight;
  refresh();
  try {
    if(!token) token=(await api("eval/token",profile)).token;
    let body;
    if (turn) body={chat,action:"reply",text,turn};
    else if (text.toLowerCase()==="checkout" && cart && Object.keys(cart.quantities).length) {
      body={chat,action:"resume",text:"checkout",limits:limit?{max_total_paise:limit}:{}};
    } else body=search(query);
    await stream(await api("genie/chat",body),trace);
  } catch(e) {
    trace.firstChild.textContent="Request interrupted";
    say(problem(e));
  } finally {
    if(token) {
      try {cart=await api("cart");}
      catch {cart=null;ready=false;say("Cart unavailable. Check before retrying.");}
    }
    busy=false;refresh();
    $("log").scrollTop=$("log").scrollHeight;
  }
}
$("compose").onsubmit=e=>{e.preventDefault();send($("text").value);};
$("text").onkeydown=e=>{
  if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();$("compose").requestSubmit();}
};
document.querySelectorAll("[data-idea]").forEach(b=>b.onclick=()=>send(b.dataset.idea));
$("checkout").onclick=()=>send("checkout");
$("reset").onclick=reset;
usual.onclick=()=>send("My usual");
$("bag").onclick=()=>$("panel").classList.add("open");
$("close").onclick=()=>$("panel").classList.remove("open");
for(const city of Object.keys(cities)) $("cities").add(new Option(city,city));
for(const [key,label] of Object.entries(diets)) $("diets").add(new Option(label,key));
for(const value of ["dairy","egg","gluten","peanut","shellfish","soy","tree_nut"]) {
  const label=add($("allergens"),"label");
  const field=add(label,"input");
  field.type="checkbox";field.value=value;
  label.append(" "+value.replace("_"," "));
}
const checks=()=>Array.from($("allergens").querySelectorAll("input"));
function openForm(next) {
  mode=next;
  const auth=["login","signup"].includes(mode);
  $("credentials").hidden=!auth;
  $("fields").hidden=["login","limit"].includes(mode);
  $("limitLabel").hidden=mode!=="limit";
  $("addressLabel").hidden=!(member||mode==="signup");
  $("title").textContent={login:"Sign in",signup:"Create account",prefs:"Food preferences",limit:"Order limit"}[mode];
  $("save").textContent=auth?$("title").textContent:"Save";
  $("switch").hidden=!auth;
  $("switch").textContent=mode==="login"?"Create account":"Already registered? Sign in";
  $("logout").hidden=!member||mode==="limit";
  $("password").value="";
  $("password").autocomplete=mode==="signup"?"new-password":"current-password";
  $("password").minLength=mode==="signup"?15:1;
  $("password").placeholder=mode==="signup"?"At least 15 characters":"";
  $("cities").value=profile.city;
  $("diets").value=profile.diet;
  $("address").value=profile.address||"";
  $("budget").value=profile.budget;
  $("limit").value=limit?limit/100:"";
  for(const c of checks()) c.checked=profile.allergens.includes(c.value);
  for(const input of $("settings").querySelectorAll("input,select")) {
    input.disabled=!!input.closest("[hidden]");
    input.required=!input.disabled&&input.type!=="checkbox"&&input.id!=="limit";
  }
  $("feedback").textContent=mode==="limit"?"Saving starts a new search.":token&&!member?
    "Changing profile or signing in ends this demo session and clears its cart.":mode==="prefs"?"Saving restarts the conversation.":"";
  if(!$("modal").open) $("modal").showModal();
}
$("modal").onclose=()=>{$("password").value="";$("email").value="";};
$("dismiss").onclick=()=>$("modal").close();
$("account").onclick=()=>openForm(member?"prefs":"login");
$("switch").onclick=()=>openForm(mode==="login"?"signup":"login");
$("cap").onclick=()=>openForm("limit");
for(const id of ["prefs","edit","location"]) $(id).onclick=()=>openForm("prefs");
$("logout").onclick=()=>$("settings").requestSubmit($("logoutSubmit"));
$("modal").oncancel=e=>{if(busy)e.preventDefault();};
$("settings").onsubmit=async e=>{
  e.preventDefault();
  if(busy) return;
  busy=true;
  const buttons=$("settings").querySelectorAll("button");
  buttons.forEach(b=>b.disabled=true);
  try {
    if(e.submitter?.id==="logoutSubmit") {
      await api("auth/logout",{});
      forget();
    } else if(mode==="limit") {
      limit=$("limit").value?Number($("limit").value)*100:null;
    } else {
      const city=$("cities").value;
      const data={city,diet:$("diets").value,budget:Number($("budget").value),
        allergens:checks().filter(c=>c.checked).map(c=>c.value)};
      if(member||mode==="signup") {
        const [latitude,longitude]=member&&city===profile.city?[profile.latitude,profile.longitude]:cities[city];
        Object.assign(data,{address:$("address").value.trim(),latitude,longitude});
      }
      if(!member&&token) {await api("auth/logout",{});forget();}
      if(mode==="prefs") profile=member?await api("profile",data,"PUT"):data;
      else {
        const body={email:$("email").value.trim(),password:$("password").value};
        if(mode==="signup") body.profile=data;
        const result=await api("auth/"+mode,body);
        token=result.token;
        try {profile=await api("profile");member=true;}
        catch(err) {forget();throw err;}
      }
    }
    $("modal").close();
    reset();
    if(token) cart=await api("cart");
  } catch(err) {
    if($("modal").open) $("feedback").textContent=problem(err);
    else {cart=null;say(problem(err));}
  } finally {
    busy=false;
    buttons.forEach(b=>b.disabled=false);
    refresh();
  }
};
refresh();
