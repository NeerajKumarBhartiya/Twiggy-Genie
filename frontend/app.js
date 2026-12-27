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
// Chat language is per page. Short answers, dish names and button values inherit it.
let language="en", pinnedLanguage=false;
function detectLanguage(text) {
  if(/[\u0900-\u0963]/.test(text)) language="hi";
  else if (/\b(aap|kitna|lagega|meetha|kuchh|namaste|namaskar|kya|rahe|kaisi|tum|mujhe|mujhko|pata|yaar|kharab|kam|mann|aaj|bhookh?|bhukh?|kuch|khaun|khana|chahiye|batao|dikhao|karo|kar do|wala|wali|bina|nahi|kaise|shukriya|dhanyavaad|rupaye|se kam|ke andar|teekha|tikha|hai)\b/i.test(text))
    language="mix";
  else if (/^(?:(?:actually|okay|ok|well|instead|yes)[, ]+)*(?:something|anything|spicy|hi|hello|hey|thanks|thank you|help|how are you|how much time|how long|when will|i am|i'm|i want|find|show|please|can you|make it|in english)\b/i.test(text))
    language="en";
}
function tr(en,hi,mix) {
  return language==="hi"?hi:language==="mix"?mix:en;
}
const phrases=new Map([
  ["Which restaurant would you like to explore?",["किस रेस्तराँ का मेन्यू देखें?","Kis restaurant ka menu dekhein?"]],
  ["No more matching restaurants. Try a new search.",["कोई और विकल्प नहीं मिला। नई खोज करें।","Aur options nahi mile. Nayi search karein."]],
  ["Okay, I’ve dropped that search. Your cart is unchanged.",["खोज रोक दी गई है। कार्ट में कोई बदलाव नहीं हुआ।","Search rok di hai. Cart nahi badla."]],
  ["What’s your limit in rupees? Try ₹300, or say cancel to start over.",["बजट बताइए, जैसे ₹300। रोकने के लिए ‘नहीं’ कहें।","Budget bataiye, jaise ₹300. Rokne ke liye ‘nahi’ kahein."]],
  ["Please enter a valid budget, like ₹300.",["सही रकम लिखें, जैसे ₹300।","Sahi amount likhein, jaise ₹300."]],
  ["Timed out. Check your order before trying again.",["समय समाप्त हुआ। दोबारा कोशिश से पहले ऑर्डर जाँचें।","Time out hua. Dobara koshish se pehle order check karein."]],
  ["No order placed. Please review a fresh preview.",["ऑर्डर नहीं किया गया। नया बिल जाँचें।","Order nahi kiya gaya. Naya bill dekhein."]],
  ["Your cart changed. Please review it again.",["कार्ट बदल गया है। दोबारा जाँचें।","Cart badal gaya. Dobara check karein."]],
  ["yes",["हाँ","Haan"]],["no",["नहीं","Nahi"]],
  ["What quantity would you like, from 1 to 99?",["कितनी प्लेट चाहिए? 1 से 99 के बीच बताइए।","Kitni plates chahiye? 1 se 99 tak bataiye."]],
  ["Order status unknown. Check orders before trying again.",["ऑर्डर की स्थिति पता नहीं चली। दोबारा कोशिश से पहले ऑर्डर जाँचें।","Order ka status pata nahi chala. Pehle orders check karein."]],
  ["Order rejected. Please request a new preview.",["ऑर्डर स्वीकार नहीं हुआ। नया बिल माँगें।","Order accept nahi hua. Naya bill maangein."]],
  ["The restaurant accepted your order.",["रेस्तराँ ने ऑर्डर स्वीकार कर लिया है।","Restaurant ne order accept kar liya hai."]],
  ["Your food is being prepared.",["आपका खाना बन रहा है।","Aapka khana ban raha hai."]],
  ["Your order is out for delivery.",["ऑर्डर डिलीवरी के लिए निकल चुका है।","Order delivery ke liye nikal gaya hai."]],
  ["Order delivered.",["ऑर्डर पहुँच गया है।","Order pahunch gaya hai."]],
  ["There is no order to manage in this chat.",["इस चैट में कोई ऑर्डर नहीं है।","Is chat mein koi order nahi hai."]],
  ["Something spicy",["कुछ तीखा","Kuch teekha"]],
  ["Something light",["कुछ हल्का","Kuch halka"]],
  ["Dessert",["कुछ मीठा","Kuch meetha"]],
  ["You’re welcome!",["आपका स्वागत है!","Khushi hui!"]],
  ["Which dish would you like to add?",["कौन सी डिश कार्ट में डालें?","Kaunsi dish cart mein daalein?"]],
  ["Which listed dish would you like to add?",["कृपया डिश का नंबर बताइए।","Dish ka number bataiye."]],
  ["Dish added.",["डिश कार्ट में डाल दी गई है।","Dish cart mein daal di hai."]],
  ["What would you like to change?",["क्या बदलना चाहेंगे?","Kya badalna chahenge?"]],
  ["Show alternatives",["दूसरे विकल्प दिखाएँ","Aur options dikhao"]],
  ["No thanks",["नहीं, धन्यवाद","Nahi, shukriya"]],
  ["No, decline",["नहीं, ऑर्डर न करें","Nahi, order mat karein"]],
  ["No order placed.",["ऑर्डर नहीं किया गया।","Order nahi kiya gaya."]],
  ["Order placed.",["ऑर्डर हो गया।","Order ho gaya."]],
  ["Cart unchanged. What else would you like?",["कार्ट में कोई बदलाव नहीं हुआ। और क्या चाहिए?","Cart nahi badla. Aur kya chahiye?"]],
  ["No changes made to your cart.",["कार्ट में कोई बदलाव नहीं हुआ।","Cart mein koi badlav nahi hua."]],
  ["What dish or cuisine are you in the mood for?",["आज क्या खाने का मन है?","Aaj kya khane ka mann hai?"]],
  ["What’s your spending limit in rupees?",["आपका बजट कितने रुपये है?","Aapka budget kitne rupaye hai?"]],
  ["Please check the amount. Try under ₹299.50.",["रकम जाँचें। जैसे ₹300 से कम।","Amount check karein. Jaise ₹300 se kam."]],
  ["Checkout unavailable. Please check your cart and limits.",["कार्ट और अपनी सीमाएँ जाँचें। अभी ऑर्डर नहीं कर सकते।","Cart aur limits check karein. Abhi checkout nahi ho sakta."]],
  ["Could not verify the result. Check your cart and order status before retrying.",["नतीजा जाँच नहीं पाए। दोबारा कोशिश से पहले कार्ट और ऑर्डर की स्थिति देखें।","Result verify nahi hua. Dobara koshish se pehle cart aur order status dekhein."]],
  ["Search is currently unavailable.",["अभी खोज उपलब्ध नहीं है।","Abhi search available nahi hai."]],
  ["Yes, cancel order",["हाँ, ऑर्डर रद्द करें","Haan, order cancel karein"]],
  ["Keep order",["ऑर्डर रखें","Order rakhein"]],
  ["No active confirmation. Review your cart before placing an order.",["पहले अपना कार्ट दोबारा देखें।","Pehle cart dobara review karein."]],
  ["Cart cleared.",["कार्ट खाली कर दिया।","Cart khaali kar diya."]],
  ["Your cart is empty.",["आपका कार्ट खाली है।","Aapka cart khaali hai."]],
  ["Dish removed.",["डिश हटा दी।","Dish hata di."]],
  ["Please review the latest cart before editing.",["पहले अपना कार्ट फिर से देख लें।","Pehle apna cart dobara dekh lein."]],
  ["Order cancelled.",["ऑर्डर रद्द हो गया।","Order cancel ho gaya."]],
  ["I did not send a cancellation request.",["रद्द करने का अनुरोध नहीं भेजा गया।","Cancel request nahi bheji gayi."]]
]);
function translated(s) {
  if(language==="en") return s;
  if(s.startsWith("Recent orders (")||s.startsWith("Yesterday’s orders ("))
    return s.replace("Recent orders (up to five)",tr("","पिछले पाँच ऑर्डर","Pichhle paanch orders"))
      .replace("Yesterday’s orders (up to five)",tr("","कल के ऑर्डर (अधिकतम पाँच)","Kal ke orders (up to five)"))
      .replace("No orders found for this session or account.",tr("","कोई ऑर्डर नहीं मिला।","Koi order nahi mila."));
  const updated=s.match(/^((?:Quantity updated to \d+|Dish removed)\.) (Total ₹.+)$/);
  if(updated) return translated(updated[1])+" "+translated(updated[2]);
  const local=(hi,mix)=>tr(s,hi,mix);
  if(s.startsWith("Your cart: ")) return s.replace("Your cart: ",local("आपका कार्ट: ","Aapka cart: "))
    .replace("Subtotal ",local("उप-योग ", "Subtotal "));
  const times=s.match(/^(.+?)(?: Original delivery estimate: (\d+) min[.])?(?: Demo time remaining: (?:(\d+) min ?)?(?:(\d+) sec)?[.])?$/);
  if(times && times.slice(2).some(Boolean)) {
    const estimate=times[2]?local(" मूल अनुमान: "," Original estimate: ")+duration(Number(times[2])*60)+".":"";
    const left=Number(times[3]||0)*60+Number(times[4]||0);
    return translated(times[1])+estimate+(left?local(" डेमो में शेष समय: "," Demo mein baaki: ")+duration(left)+".":"");
  }
  if(phrases.has(s)) return local(...phrases.get(s));
  if(/^(?:Namaste|Hi)! (?:What are you craving today|You can continue|What.+your budget in rupees|Your cart is saved)/.test(s)) {
    if(turn) return local("नमस्ते! पिछली बातचीत जारी रख सकते हैं।","Namaste! Jahan ruke the, wahin se aage badhein?");
    if(budgetFor) return translated("What’s your spending limit in rupees?");
    return local("नमस्ते! आज आपका क्या खाने का मन है?","Namaste! Aaj kya khane ka mann hai?");
  }
  if(s.startsWith("Kya khana")||s.startsWith("What sounds good")||s.startsWith("Let’s start"))
    return local("कुछ तीखा, हल्का या मीठा खाना चाहेंगे?","Kuch teekha, halka ya meetha khana chahenge?");
  if(s.startsWith("I’m ready")) return local("मैं मदद के लिए तैयार हूँ। क्या चाहिए?","Main madad ke liye taiyaar hoon. Kya chahiye?");
  if(s.startsWith("I can find food")) return local("मैं खाना खोजने, कार्ट बदलने और ऑर्डर की स्थिति देखने में मदद कर सकता हूँ।","Main food search, cart aur order tracking mein madad kar sakta hoon.");
  const amount=s.match(/₹[\d,]+(?:\.\d+)?/)?.[0];
  let m=s.match(/^Total ₹[\d.]+, ETA (\d+) min\. Place this order/);
  if(m&&amount) return local(`कुल ${amount}। समय लगभग ${m[1]} मिनट। ऑर्डर करें? हाँ या नहीं कहें।`,`Total ${amount}. Lagbhag ${m[1]} min. Order karein? Haan ya nahi?`);
  if(amount&&s.endsWith("Confirm again with a new yes?")) {
    const threshold=s.includes("₹2,000")?"₹2,000":local("आपके बजट","aapke budget");
    return local(`${amount} की राशि ${threshold} से ज़्यादा है। पक्का करने के लिए फिर से हाँ कहें।`,`${amount} ka bill ${threshold} se zyada hai. Confirm karne ke liye dobara haan kahein.`);
  }
  if(s.startsWith("Your cart")&&s.includes("exceeds your spending limit")) {
    const hint=s.includes("Make it one")?local(" ‘एक कर दो’ कहें।"," ‘Ek kar do’ boliye."):"";
    return local(`बिल ${amount||""} आपके बजट से ज़्यादा है।`,`Bill ${amount||""} aapke budget se zyada hai.`)+hint;
  }
  m=s.match(/^Quantity updated to (\d+)\.$/);
  if(m) return local(`मात्रा अब ${m[1]} है।`,`Quantity ab ${m[1]} hai.`);
  m=s.match(/^The quantity is already (\d+)\.$/);
  if(m) return local(`मात्रा पहले से ${m[1]} है।`,`Quantity pehle se ${m[1]} hai.`);
  const missing=s.match(/^No (.+) matched in this city with your filters[.]/);
  if(missing) return local(
    "आपकी शर्तों के साथ इस शहर में "+missing[1]+" नहीं मिली। दूसरे रेस्तराँ और व्यंजन दिखाऊँ?",
    "Aapki sharton par is city mein "+missing[1]+" nahi mili. Doosre restaurants aur dishes dikhaun?");
  if(s.startsWith("I couldn't find")&&s.endsWith("?"))
    return local("आपकी शर्तों पर यह नहीं मिला। क्या इन्हीं शर्तों पर दूसरे विकल्प दिखाऊँ?","Aapki sharton par yeh nahi mila. Unhi sharton par aur options dikhaun?");
  if(s.startsWith("No matches within")) return local("इन शर्तों पर कुछ नहीं मिला। और क्या खोजें?","In sharton par kuch nahi mila. Aur kya dhoondhein?");
  if(s.startsWith("Here are alternatives.")||s.includes(" Selecting one option adds ")) {
    const units=s.match(/adds (\d+) portions/);
    return translated("Which dish would you like to add?")+(units?local(` चुनने पर ${units[1]} प्लेट जुड़ेंगी। दाम प्रति प्लेट है।`,` ${units[1]} plates judengi. Price per plate hai.`):"");
  }
  m=s.match(/^Cancel your latest order ending in (\w+)\?/);
  if(m) return local(`क्या ${m[1]} पर समाप्त होने वाला ऑर्डर रद्द करें? हाँ या नहीं?`,`Kya ${m[1]} wala order cancel karein? Haan ya nahi?`);
  return s; // Preserve unfamiliar server details verbatim.
}
function chatCommand(text) {
  const key=text.toLowerCase().replace(/\s+/g," ").replace(/[.!।]+$/,"");
  if(/^(?:order kar do|order karo|order kr do|ऑर्डर कर दो|order|review order|please placed order|please place order|pay|place my order|place the order|please place my order)$/.test(key)) return "checkout";
  const commands=new Map([
    ["पहला","first"],["पहला वाला","first"],["पहला वाला डाल दो","first"],
    ["pehla wala","first"],["pehla wala add karo","first"],["पहला वाला जोड़ दो","first"],
    ["दूसरा","second"],["दूसरा वाला","second"],["dusra wala","second"],
    ["तीसरा","third"],["teesra wala","third"],["बिल दिखाओ","checkout"],
    ["बिल दिखाइए","checkout"],["ऑर्डर कहाँ है","track order"],
    ["ऑर्डर रद्द करो","cancel order"]
  ]);
  const qty=key.match(/^(एक|दो|तीन|चार|पाँच|पांच|[1-9]\d?) कर दो$/);
  if(qty) return "make it "+({एक:1,दो:2,तीन:3,चार:4,पाँच:5,पांच:5}[qty[1]]||qty[1]);
  return commands.get(key)??text; // Never infer approval from a longer sentence.
}
const say=(text,cls="")=>add($("log"),"div",cls==="mine"?text:translated(text),"bubble "+cls);
// Feedback is a ranking hint only. Never persist guest choices or credentials.
let votes={};
const clearVotes=$("clearVotes");
const voteKey=()=>member&&profile.user_id?"twiggy:picks:v1:"+profile.user_id:null;
function readVotes() {
  votes={};
  const key=voteKey();
  if(key) {
    try {
      const raw=JSON.parse(localStorage.getItem(key)||"{}");
      votes=Object.fromEntries(Object.entries(raw).filter(([id,v])=>
        /^R[0-9]{3}$/.test(id)&&(v===1||v===-1)).slice(-120));
    } catch {votes={};}
  }
}
function saveVotes() {
  const key=voteKey();
  const empty=!Object.keys(votes).length;
  clearVotes.hidden=empty;
  if(key) {
    try {
      if(empty) localStorage.removeItem(key);
      else localStorage.setItem(key,JSON.stringify(votes));
    } catch {return false;}
  }
  return true;
}
clearVotes.onclick=()=>{
  votes={};
  if(!saveVotes()) {
    clearVotes.hidden=false;
    clearVotes.textContent="Couldn’t clear browser storage. Retry";
  }
};
const rationale={
  rain:["Rainy day pick","बारिश की पसंद","Baarish ki pasand"],
  heat:["Hot weather pick","गर्मी की पसंद","Garmi ki pasand"],
  liked:["You liked this place","आपकी पसंद","Aapki pasand"],
  ordered:["You’ve ordered here","पहले यहाँ से मँगाया है","Pehle yahan se mangaya hai"],
  taste:["Cuisine you’ve liked or ordered","आपकी पसंद का खाना","Pasand ki cuisine"],
  breakfast:["Breakfast idea","नाश्ते के लिए","Nashta"],
  lunch:["Lunch idea","दोपहर के लिए","Lunch ke liye"],
  snack:["Evening snack idea","शाम का नाश्ता","Shaam ka nashta"],
  dinner:["Dinner idea","रात के लिए","Dinner ke liye"],
  group:["More weight on variety","विविधता को प्राथमिकता","Variety pe focus"],
  quick:["Faster delivery prioritised","जल्दी डिलीवरी को प्राथमिकता","Jaldi delivery pe focus"],
  comfort:["Comfort food idea","मनपसंद खाने का सुझाव","Comfort food"],
  sweet:["Dessert idea","मीठे का सुझाव","Kuch meetha"],
  light:["Light meal idea","हल्के खाने का सुझाव","Halka khana"]
};
function explain(pick,o) {
  const hints=(o.reasons||[]).filter(k=>Object.hasOwn(rationale,k)).map(k=>tr(...rationale[k]));
  if(o.price_cap) hints.push(tr("Up to ","अधिकतम ","Limit ")+money(o.price_cap)+tr(" per dish"," प्रति डिश"," per dish"));
  if(o.matching_dishes) hints.push(o.matching_dishes+" "+tr(
    o.matching_dishes===1?"matching dish":"matching dishes","मेल खाते व्यंजन","matching dishes"));
  if(hints.length) add(pick,"small",hints.join(" · "),"reason");
}
function feedback(card,o) {
  const id=o.restaurant_id;
  if(!/^R[0-9]{3}$/.test(id)) return;
  const bar=add(card,"div","","rating-controls");
  const buttons=[tr("Like","पसंद","Pasand"),tr("Less often","कम दिखाएँ","Kam dikhao")]
    .map(label=>add(bar,"button",label,"action"));
  const note=add(bar,"small");
  note.setAttribute("role","status");
  const render=()=>buttons.forEach((button,i)=>{
    const value=i===0?1:-1;
    button.setAttribute("aria-pressed",String(votes[id]===value));
    button.setAttribute("aria-label",button.textContent+" · "+o.restaurant_name);
    button.onclick=()=>{
      if(votes[id]===value) delete votes[id];
      else votes[id]=value;
      const saved=saveVotes();
      note.textContent=!saved?"Browser storage unavailable":votes[id]?
        tr("For future picks","अगले सुझावों के लिए","Agli baar se"):tr("Removed","हटाया","Hata diya");
      render();
    };
  });
  render();
}

function refresh() {
  clearVotes.hidden=!Object.keys(votes).length;
  usual.hidden=!member;
  usual.disabled=busy;
  $("city").textContent=profile.city;
  $("location").setAttribute("aria-label","Change delivery city, currently "+profile.city);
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
    const name=cart.names?.[id]||names.get(id)||"Dish";
    add(row,"b",n+" × "+name);
    const price=cart.unit_prices?.[id];
    if(Number.isSafeInteger(price)) add(row,"small",money(price)+" × "+n+" = "+money(price*n));
    const controls=add(row,"div","","cart-actions");
    for(const [label,command,disabled] of [
      ["−","set "+id+" to "+(n-1),n<=1],
      ["+","set "+id+" to "+(n+1),n>=99],
      ["Remove","remove "+id,false]
    ]) {
      const control=add(controls,"button",label);
      control.disabled=busy||disabled;
      control.setAttribute("aria-label",label+" "+name);
      control.onclick=()=>send(command,true,label+" "+name);
    }
  }
  if (!count) {
    const empty=add(list,"div","","empty");
    empty.append(icon("bag"));
    add(empty,"b","Your cart is empty");
    add(empty,"p","Choose a dish in chat to see your items and subtotal here.");
  } else if (cart.blocked_reason) add(list,"p","Cart needs review. Check your preferences.");
  if(count) {
    const clear=add(add(list,"div","","cart-actions"),"button","Clear cart");
    clear.disabled=busy;
    clear.onclick=()=>send("clear cart",true);
  }
  $("total").textContent=cart?.totals?money(cart.totals.subtotal_paise):count?"—":"₹0";
  const subtotal=cart?.totals?.subtotal_paise;
  const warning=$("budgetWarning");
  const fixed=limit!==null && subtotal>limit;
  const cap=fixed?limit:profile.budget*100;
  warning.hidden=!(count && Number.isSafeInteger(subtotal) && subtotal>cap);
  warning.textContent=warning.hidden?"":money(subtotal-cap)+" "+
    (fixed?tr("over your order limit", "तय सीमा से अधिक", "order limit se zyada"):
           tr("over your saved budget", "बजट से अधिक", "budget se zyada"))+
    " ("+money(cap)+") · "+tr("before fees", "शुल्क से पहले", "fees se pehle");
  $("count").textContent=count;
  $("items").textContent=count===1?"1 item":count+" items";
  $("checkout").disabled=busy||!count||!!cart.blocked_reason;
  for(const id of ["text","reset","account","location","prefs","edit","cap","send","voice"]) $(id).disabled=busy;
}
let budgetFor="", fresh=true, allergyQuestion=false;
function reset() {
  allergyQuestion=false;
  if(!pinnedLanguage) language='en';
  fresh=true;
  budgetFor="";
  stopTracking();
  turn="";
  ready=false;
  $("log").replaceChildren(welcome);
  $("text").value="";
  refresh();
}
const tabKey="twiggy.member";
function forget(keepGuest=false) {
  try {sessionStorage.removeItem(tabKey);sessionStorage.removeItem("twiggy.tracking");} catch {}
  pinnedLanguage=false;
  if(!keepGuest || member) {
    votes={}; limit=null; profile=defaults();
  }
  token=""; member=false; cart=null;
  names.clear(); chat=crypto.randomUUID(); reset();
}
async function api(path,body,method=body?"POST":"GET") {
  const headers={};
  if(token) headers.Authorization="Bearer "+token;
  if(body) headers["Content-Type"]="application/json";
  // Retry only reads. A lost checkout response must never replay a write.
  const read=()=>fetch("/api/"+path,{method,headers,body:JSON.stringify(body),
    redirect:"error",cache:"no-store",signal:AbortSignal.timeout(60000)});
  let res=await read();
  if(method==="GET" && [502,503,504].includes(res.status)) {
    await new Promise(resolve=>setTimeout(resolve,1200));
    res=await read();
  }
  if (!res.ok) {
    if(res.status===401 && token && headers.Authorization==="Bearer "+token) {
      // Keep guest settings only. Discard the old cart and all approval state.
      const guest=!member && (path==="genie/chat" || path==="cart");
      forget(guest);
      if(guest) throw new Error("guest_expired");
    }
    throw new Error(String(res.status));
  }
  if(path==="genie/chat") return res;
  if(res.status!==204) return res.json();
}
function problem(e) {
  if(e.message==="guest_expired") return tr(
    "Guest session ended. Your food preferences are still here. Start a new search. The previous cart is unavailable.",
    "गेस्ट सत्र समाप्त हुआ। खाने की पसंद सुरक्षित है। नई खोज करें। पुराना कार्ट उपलब्ध नहीं है।",
    "Guest session khatam ho gaya. Food preferences wahi hain. Nayi search karein. Purana cart available nahi hai.");
  if (["502","503","504"].includes(e.message)) return "Service temporarily unavailable. Check your cart and order history before retrying.";
  if (e.message==="501") return "Preview only. Start the commerce server to use chat.";
  if (e.name==="TimeoutError") return "Timed out. Check your order before trying again.";
  return ({"401":"Sign in again or check your credentials.","409":"This request conflicts with existing data.",
    "422":"Check the fields and try again.","429":"Too many attempts. Please wait a minute.",
    "503":"Search is currently unavailable."})[e.message]||"Could not verify the result. Check your cart and order status before retrying.";
}
function button(label,value) {
  const b=add($("log"),"button",translated(label),"action");
  b.onclick=()=>send(value,true);
}
const stages=[
  ["PLACED","Order placed"],["ACCEPTED","Restaurant accepted"],
  ["PREPARING","Preparing your food"],["OUT_FOR_DELIVERY","Out for delivery"],
  ["DELIVERED","Delivered"]
];
let tracking=null;
function duration(seconds) {
  const minutes=Math.floor(seconds/60), rest=seconds%60;
  return [minutes?minutes+tr(" min"," मिनट"," min"):"",
          rest?rest+tr(" sec"," सेकंड"," sec"):""].filter(Boolean).join(" ");
}
function stopClock(view) {
  clearInterval(view.timer);
  view.clock.hidden=true;
}
function timing(view,data) {
  if(view.index<0 || view.index===4) return;
  if(Number.isSafeInteger(data.eta_minutes) && data.eta_minutes>0) {
    view.estimate.textContent=tr("Original delivery estimate","डिलीवरी का मूल अनुमान","Delivery ka original estimate")
      +" · "+duration(data.eta_minutes*60);
    view.estimate.hidden=false;
  }
  if(!Number.isSafeInteger(data.demo_seconds) || data.demo_seconds<=0) return;
  stopClock(view);
  const deadline=performance.now()+data.demo_seconds*1000;
  function tick() {
    const remaining=Math.ceil((deadline-performance.now())/1000);
    if(remaining<=0) {
      clearInterval(view.timer);
      view.clock.textContent=tr("Checking delivery status…","स्थिति जाँच रहे हैं…","Status check ho raha hai…");
      return;
    }
    view.clock.textContent=tr("Demo countdown","डेमो में शेष समय","Demo mein baaki")+" · "+duration(remaining);
  }
  view.clock.hidden=false;
  view.timer=setInterval(tick,1000);
  tick();
}
function stopTracking() {
  if(!tracking) return;
  stopClock(tracking);
  tracking.controller.abort();
  tracking.card.remove();
  tracking=null;
}
function paintOrder(view,stage) {
  const index=stages.findIndex(([key])=>key===stage);
  if(index<0 && stage!=="CANCELLED") throw new Error("Unknown stage");
  if(view.index!==undefined && (view.index<0 || (index>=0 && index<view.index))) return;
  view.index=index;
  view.stage=stage;
  if(member) try {
    if(index<0 || index===4) sessionStorage.removeItem("twiggy.tracking");
    else sessionStorage.setItem("twiggy.tracking",JSON.stringify({id:view.id,stage}));
  } catch {}
  view.title.textContent=index<0?"Order cancelled":stages[index][1];
  view.caption.textContent=index<0?"Cancelled":index===4?"Complete":"Live · "+(index+1)+" of 5";
  view.steps.hidden=index<0;
  Array.from(view.steps.children).forEach((step,i)=>step.classList.toggle("done",i<=index));
  if(index<0 || index>=2) view.cancel.hidden=true;
  if(index<0 || index===4) {
    view.check.hidden=true;
    stopClock(view);
    view.estimate.hidden=true;
  }
}
async function followOrder(id,stage,retries=2) {
  stopTracking();
  const card=add($("log"),"section","","delivery");
  const header=add(card,"div","","delivery-head");
  const title=add(header,"strong"), caption=add(header,"small");
  title.setAttribute("role","status");
  const steps=add(card,"div","","delivery-steps");
  steps.setAttribute("aria-hidden","true");
  stages.forEach(()=>add(steps,"span"));
  const estimate=add(card,"div","","delivery-estimate");
  const clock=add(card,"div","","delivery-clock");
  estimate.hidden=clock.hidden=true;
  clock.setAttribute("aria-live","off");
  add(card,"small",tr("Simulated order · Demo runs on an accelerated clock.",
    "डेमो ऑर्डर · समय तेज़ी से चलता है।","Demo order · Simulation tez chalti hai."),"delivery-note");
  const check=add(card,"button","Track order","action");
  const cancel=add(card,"button","Cancel order","action");
  check.onclick=()=>send("track order");
  cancel.onclick=()=>send("cancel order");
  const controller=new AbortController();
  const view={card,title,caption,steps,estimate,clock,check,cancel,controller,id};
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
      timing(view,data);
    }
    if(!check.hidden) throw new Error("Tracking interrupted");
  } catch {
    controller.abort();
    if(tracking!==view || check.hidden) return;
    stopClock(view);
    caption.textContent="Paused · tap Track order";
    if(retries>0) setTimeout(function reconnect(){
      if(tracking!==view || check.hidden) return;
      if(busy) {setTimeout(reconnect,1000);return;}
      void followOrder(id,view.stage,retries-1);
    },3000);
  }
}
function reply(r,bubble) {
  allergyQuestion=!!r.needs_search && !!r.allergy_question;
  turn=r.needs_search ? null : r.turn;
  ready=!!r.cart && !!turn;
  if(bubble) bubble.textContent=translated(r.message);
  else say(r.message);
  if (!turn) return;
  if(r.offer_alternatives) {
    button("Show alternatives","yes");
    button("No thanks","no");
    return;
  }
  r.restaurants?.forEach((o,i)=>{
    const card=add($("log"),"div","","venue");
    const pick=add(card,"button","","action venue-pick");
    add(pick,"strong",(i+1)+". "+o.restaurant_name);
    add(pick,"span",o.cuisine+" · ★ "+o.restaurant_rating.toFixed(1));
    add(pick,"small",tr("From ","से ","From ")+money(o.min_price_paise)+
      tr(" · Fastest "," · सबसे तेज़ "," · Fastest ")+o.fastest_eta_minutes+" min");
    explain(pick,o);
    pick.onclick=()=>send(String(i+1),true);
    const skip=add(card,"button",tr("Skip","हटाएँ","Skip"),"action venue-skip");
    skip.setAttribute("aria-label",tr("Skip ","हटाएँ ","Skip ")+o.restaurant_name);
    feedback(card,o);
    skip.onclick=()=>send("skip "+(i+1),true);
  });
  if(r.restaurants?.length) add($("log"),"small",voteKey()?
    tr("Feedback saved for your account in this browser.","राय इसी ब्राउज़र में सहेजी जाएगी।","Feedback isi browser mein save hoga."):
    tr("Guest feedback lasts until reload.","राय रीलोड तक रहेगी।","Feedback reload tak rahega."));
  r.options?.forEach((o,i)=>{

    names.set(o.id,o.name);
    const dish=add($("log"),"button","","action dish-pick");
    add(dish,"strong",(i+1)+". "+o.name);
    add(dish,"b",money(o.price_paise));
    add(dish,"small",o.restaurant_name+" · "+o.eta_minutes+" min · "+
      tr("Spice","तीखापन","Spice")+" "+o.spice_level);
    dish.onclick=()=>send(String(i+1),true);
  });
  if(r.browse) {
    const tools=add($("log"),"div","","browse-actions");
    const option=(label,value)=>{add(tools,"button",label,"action").onclick=()=>send(value,true)};
    option(tr("Show more","और दिखाएँ","Kuch aur"),"more");
    option(tr("Cheaper","सस्ता","Sasta"),"cheaper");
    option(tr("Another cuisine","कुछ अलग","Kuch alag"),"something different");
    option(tr("Surprise me","आप चुनें","Tum decide karo"),"surprise me");
    if(r.options?.length) {
      const share=add(tools,"button","Group basket","action");
      share.onclick=()=>openGroup(true);
    }
    if(r.options?.length) option(tr("Skip restaurant","रेस्तराँ हटाएँ","Restaurant skip karo"),"skip this restaurant");
  }
  if(r.quote) {
    const q=r.quote, lines=[];
    for(const d of q.deliveries) {
      lines.push(d.restaurant_name);
      for(const item of d.items) {
        names.set(item.dish_id,item.name);
        lines.push(item.quantity+" × "+item.name+" · "+money(item.line_paise));
      }
    }
    lines.push(tr("Fees ","शुल्क ","Fees ")+money(q.totals.fees_paise),tr("Total ","कुल ","Total ")+money(q.totals.total_paise)+" · "+q.eta_minutes+tr(" min"," मिनट"," min"));
    say(lines.join("\n"));
    button(tr("Yes, confirm ","हाँ, पुष्टि करें ","Haan, confirm ")+money(q.totals.total_paise),"yes");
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
function weatherNote(data) {
  const note=add($("log"),"small","","weather-note");
  if(!Number.isFinite(data.celsius)) {
    note.textContent=tr("Live weather is temporarily unavailable. Using time of day and your preferences.",
      "मौसम उपलब्ध नहीं है। समय के अनुसार सुझाव।","Weather nahi mila. Samay ke hisaab se picks.");
    return;
  }
  const condition=data.hint==="rain"?tr("Rain","बारिश","Baarish"):
    data.hint==="heat"?tr("Hot","गर्मी","Garmi"):tr("Dry","सूखा","Dry");
  const label=data.stale?tr("Cached (under 1 hour) · ","पिछले घंटे का मौसम · ","Pichhle ghante ka weather · "):"";
  note.textContent=label+data.city+" · "+data.celsius+" °C · "+condition+" · ";
  const forecast=data.source==="met.no";
  const source=add(note,"a",forecast?"Forecast · MET Norway (CC BY 4.0)":"Open-Meteo");
  source.href=forecast?"https://api.met.no/doc/License":"https://open-meteo.com/";
  source.target="_blank";
  source.rel="noopener noreferrer";
}

async function stream(res,trace) {
  let final=null, bubble=null, text="";
  try {
    for await(const {event,data} of frames(res)) {
      if(final) throw new Error("Unexpected trailing event");
      if(event==="tool") {
        trace.firstChild.textContent=data.label+" · "+data.state;
        add(trace,"div",(data.label?data.label+" · ":"")+data.tool+" · "+data.state);
      } else if(event==="weather") {
        weatherNote(data);
      } else if(event==="delta" && typeof data.text==="string") {
        text+=data.text;
        // Local translations need a complete template before display.
        if(language==="en") {
          bubble??=add($("log"),"div","","bubble");
          bubble.textContent=text;
        }
      } else if(event==="reply") final=data;
      else throw new Error("stream");
      $("log").scrollTop=$("log").scrollHeight;
    }
    if(!final || (text && text!==final.message)) throw new Error("Incomplete reply");
  } catch(error) {
    bubble?.remove();
    throw error;
  }
  trace.firstChild.textContent="Tool activity ("+(trace.childElementCount-1)+" events)";
  trace.open=false;
  if(trace.childElementCount===1) trace.remove();
  if(text && !bubble) {
    const parts=translated(final.message).split(" ");
    bubble=add($("log"),"div","","bubble");
    const stride=Math.max(2,Math.ceil(parts.length/10));
    for(let i=stride;i<parts.length;i+=stride) {
      bubble.textContent=parts.slice(0,i).join(" ");
      $("log").scrollTop=$("log").scrollHeight;
      await new Promise(resolve=>setTimeout(resolve,30));
    }
  }
  reply(final,bubble);
  $("log").scrollTop=$("log").scrollHeight;
}
function search(text) {
  const filters={}, limits={};
  const prices = /\b(?:under|below|less\s+than|up to|maximum|max)\s*(₹|rs\.?|inr)?\s*([+-]?[\d.,]+)/gi;
  const normalized=text.replace(/₹?(\d+(?:\.\d{1,2})?) or less\b/gi,"up to ₹$1").replace(/(\d[\d,.]*)\s*(?:रुपये|रुपए|rupaye)?\s*(?:से कम|के अंदर|तक|ke andar|tak)(?=\s|$|[.,!?।])/gi,"$1 se kam").replace(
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
    const cap=paise-Number(/^(under|below|less)/i.test(m[0]));
    filters.max_unit_paise = Math.min(filters.max_unit_paise ?? cap, cap);
    limits.max_total_paise = filters.max_unit_paise;
  }
  const eta = text.match(/\b(\d+)\s*(?:mins?|minutes?)\b/i);
  if(limit) limits.max_total_paise=Math.min(limit,limits.max_total_paise??limit);
  if(/^(picks for me|quick bite|family dinner|comfort food|rainy day|hot weather|show restaurants|what should i eat now)[.!?]*$/i.test(text)) {
    const cap=Math.min(profile.budget*100,limits.max_total_paise??Infinity);
    if(Number.isSafeInteger(cap)&&cap>0) filters.max_unit_paise=cap;
  }
  if(eta) filters.max_eta_minutes=limits.max_eta_minutes=Number(eta[1]);
  return {chat,action:"search",text,filters,limits,language,fresh};
}
function opening(text) {
  const words=text.toLowerCase().replace(/\s+/g," ").replace(/[\s!.,?।👋]+$/u,"");
  if(!turn && !budgetFor && /^(yes|haan|हाँ|confirm)$/.test(words))
    return {message:"No active confirmation. Review your cart before placing an order."};
  if(/^(hi+|hello+|hey+|namaste|namaskar|नमस्ते|good morning|good afternoon|good evening)( there| genie| twiggy genie)?$/.test(words)||text==="👋") {
    const hello=/^(nam|नम)/.test(words)?"Namaste!":"Hi!";
    if(turn) return {message:hello+" You can continue where you left off."};
    if(budgetFor) return {message:hello+" What’s your budget in rupees?"};
    if(Object.keys(cart?.quantities||{}).length)
      return {message:hello+" Your cart is saved. Review it or tell me what else you’d like."};
    return {message:hello+" What are you craving today?"};
  }
  if(!turn && /^(?:mai|main) bhi (?:badhiya|badiya|theek) (?:hoon|hu|hun)$/.test(words))
    return {message:"Achha laga sunke! Jab mann ho, batao kya khana hai."};
  // Decline a suggestion locally. Active approvals always go to the server.
  if(!turn && allergyQuestion && !fresh && /^(no|nope|none|nahi|nahin|नहीं|नही|no allergies)$/.test(words)) return {query:text};
  if(!turn && /^(?:no(?: thanks)?|nope|nahi(?: yaar)?|nahin|kuchh? nahi|नहीं|कुछ नहीं)$/.test(words)) {
    budgetFor="";
    document.querySelectorAll(".suggestion").forEach(b=>b.disabled=true);
    return {message:tr("No problem. I’ll pause here.", "ठीक है, जब मन हो तब बताइए।",
      "Theek hai, jab mann ho bata dena.")};
  }
  if(/^(thanks|thank you|thank you so much|shukriya|dhanyavaad|धन्यवाद)$/.test(words))
    return {message:"You’re welcome!"};
  if(/^(?:(?:hi|hey|hello)[, ]+)?(?:kya kar (?:rahe|rahi) ho|kya chal raha hai|क्या कर रहे हो|क्या चल रहा है|what are you doing|what['’]?s up)$/.test(words)) {
    if(turn) return {message:tr("I’m here. We can pick up where we left off.",
      "हम वहीं से आगे बढ़ सकते हैं जहाँ रुके थे।","Jahan ruke the, wahin se aage badhein?")};
    if(budgetFor) return {message:"What’s your spending limit in rupees?"};
    return {message:tr("Thinking about food, as usual! What are you in the mood for?",
      "बस, आज के खाने की बात करते हैं! क्या खाने का मन है?",
      "Bas, khaane ki baat karne ko ready hoon! Aaj kya scene hai?")};
  }
  if(/^(?:(?:hi|hey|hello|namaste|नमस्ते)[, ]+)?(?:कैसे हो|आप कैसे हैं|how are you|(?:aap |tum )?kaise (?:ho|hain)|kya haal hai)$/.test(words))
    return {message:turn?"I’m ready to help. We can continue where we left off.":
      budgetFor?"I’m ready to help. What’s your budget in rupees?":
      tr("Hi! I’m ready to help. How’s your day going?", "नमस्ते! आप कैसे हैं?", "Hi! Main badhiya hoon. Aap kaise ho?")};
  if(/^(मदद|help|what can you do|how does this work)$/.test(words))
    return {message:"I can find food, edit your cart and track simulated orders. Try “spicy veg under ₹300”."};
  // Leave real selections, quantity changes and confirmations to the server.
  if(turn) return {query:text};
  if(/orders$|order history|order yesterday|mere orders|मेरे ऑर्डर|कल मैंने/.test(words) || isCartEdit(words) || /\b(?:cart|basket|order status|track my|where is my order|delivery status|what have i added|show selected items)\b/.test(words)) {
    budgetFor="";
    return {query:text};
  }
  if(budgetFor) {
    if(/^(cancel|stop|no|nahi|नहीं|रद्द|never mind|nevermind)$/.test(words)) {
      budgetFor="";
      document.querySelectorAll(".suggestion").forEach(b=>b.disabled=true);
      return {message:"Okay, I’ve dropped that search. Your cart is unchanged."};
    }
    if(words==="checkout" && Object.keys(cart?.quantities||{}).length) {
      budgetFor="";
      return {query:text};
    }
    const match=words.match(/^(?:(?:around|under|below|max|up to|about|lagbhag) )?(?:₹|rs\.?|inr)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)(?: ?(?:rupees|rupaye tak|रुपये तक|rupaye|rs|se kam|ke andar|तक|रुपये|से कम|के अंदर))?$/);
    if(!match) {
      // Keep follow-up constraints verbatim until the budget is supplied.
      // Only search after an amount. Never turn a pending reply into checkout.
      const combined=budgetFor+", "+text;
      if(combined.length>475) {
        budgetFor="";
        return {message:"Please resend the full request with all restrictions and your budget."};
      }
      if(!/[a-zA-Z\u0900-\u0963]/.test(text))
        return {message:"Please enter a valid budget, like ₹300."};
      const parsed=search(combined);
      if(!parsed) return {message:"Please resend your restrictions with a valid amount."};
      if(/(?:under|below|less than)\s*(?:₹|rs\.?|inr)?\s*\d/i.test(text) && parsed.filters.max_unit_paise!=null) {
        budgetFor="";
        return {query:combined};
      }
      budgetFor=combined;
      return {message:tr("I’ll include that in the search. What’s your budget in rupees?",
        "इसे खोज में शामिल करूँगा। आपका बजट कितने रुपये है?",
        "Isse search mein shamil karunga. Budget kitna hai?")};
    }
    const query=budgetFor+" under ₹"+match[1];
    if(search(query)===null) return {message:"Please enter a valid budget, like ₹300."};
    budgetFor="";
    return {query};
  }
  if(/^(?:(?:mai|main|mujhe) )?(?:kuchh? )?(?:meetha|mitha|मीठा)(?: dish| chahiye)?$/.test(words)) {
    budgetFor="";
    return {query:text};
  }
  if(/^(?:मुझे )?(?:कुछ )?(?:तीखा|हल्का|मीठा)(?: खाना है)?$/.test(words) ||
      /^(?:mujhe )?(?:kuch )?(?:teekha|halka|meetha)(?: khana hai)?$/.test(words)) {
    budgetFor=words;
    return {message:"What’s your spending limit in rupees?",choices:["₹150","₹250","₹300"]};
  }
  // Only standalone requests qualify. Pass dishes, allergies and active turns through.
  if(/^(?:मुझे )?कुछ अच्छा खाने का मन है$/.test(words) ||
      /^(?:(?:mujhe|mujko|mujhko) )?(?:bahut |bohot )?(?:bhookh?|bhukh?) lagi (?:hai|h|he)$/.test(words) ||
      /^(?:मुझे )?(?:बहुत )?भूख लगी है$/.test(words) ||
      /^(?:kuch (?:accha|achha|khaane ko|khane ko) (?:batao|suggest karo)|kya khaun)$/.test(words))
    return {message:"Kya khana pasand karenge? Pick a flavour or tell me your budget.",
      choices:["Something spicy","Something light","Dessert"]};
  if(/^(?:i don['’]?t know,? |not sure,? )?(?:suggest something|recommend something|i am hungry|i['’]?m hungry|anything|something|kuch suggest karo|kuch bhi)$/.test(words))
    return {message:"What sounds good right now — something spicy, something light or a dessert?",
      choices:["Something spicy","Something light","Dessert"]};
  if(/^(?:i don['’]?t know|not sure)$/.test(words))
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
      const choice=add($("log"),"button",translated(label),"action suggestion");
      choice.onclick=()=>send(label,true);
    }
  }
  $("log").scrollTop=$("log").scrollHeight;
}
function isCartEdit(text) {
  return /^(?:(?:yes|haan|actually|please),? )*(?:but )?(?:change|update|reduce|increase|i want only|remove|clear|empty|delete|make|set|(?:isko |ise )?(?:ek|do|teen|chaar|paanch|\d+) (?:kar do|kardo))\b/i.test(text);
}
// Only standalone attribution questions are local. Keep the pending turn intact.
function creatorReply(text) {
  const q=text.normalize("NFKC").toLowerCase().replace(/[’]/g,"'")
    .replace(/[.,!?।:]/g," ").replace(/\s+/g," ").trim()
    .replace(/^(?:(?:hi|hey|hello|bhai|please|namaste|अरे|भाई) )+/, "")
    .replace(/^(?:(?:twiggy )?genie|जीनी) /,"");
  const subject="(?:you|(?:twiggy )?genie|this (?:app|bot|chatbot|assistant))";
  const role="(?:creator|developer|builder|maker)";
  let lang;
  if(new RegExp("^(?:can you tell me |tell me )?(?:who (?:made|built|created|designed|developed|coded|programmed) "+subject+
      "|who(?: is|'s) (?:your "+role+"|the "+role+" of "+subject+"|behind "+subject+")|who (?:are you|was "+subject+") (?:made|built|developed|created) by)$").test(q))
    lang="en";
  else if(/^(?:(?:tumhe|tumhein|tumko|tujhe|aapko|apko|(?:twiggy )?genie ko|is app ko) kis ?ne (?:banaya|bnaya|banaaya|develop kiya|code kiya)(?: hai| tha)?|kis ?ne (?:tumhe|tumko|aapko) banaya(?: hai)?|(?:tumhara|tumhare|aapka|apka|aapke|genie ka) (?:creator|developer|maker) (?:kaun|kon)(?: hai| hain)?)$/.test(q))
    lang="mix";
  else if(/^(?:(?:तुम्हें|तुम्हे|तुमको|आपको|तुझे|जीनी को|इस ऐप को) किस ?ने बनाया(?: है| था)?|किस ?ने (?:तुम्हें|आपको) बनाया(?: है)?|(?:आपके|तुम्हारे|आपका|तुम्हारा) (?:निर्माता|डेवलपर|क्रिएटर) कौन(?: हैं| है)?)$/.test(q))
    lang="hi";
  else return "";
  return {
    en:"Neeraj Kumar built Twiggy Genie.",
    mix:"Twiggy Genie ko Neeraj Kumar ne banaya hai.",
    hi:"Twiggy Genie को Neeraj Kumar ने बनाया है।"
  }[pinnedLanguage?language:lang];
}
function requestedLanguage(text) {
  const pattern=/\b(?:(?:please )?(?:reply in|respond in|switch to|continue in|speak in) (english|hindi|hinglish)|(english|hindi|hinglish) (?:please|mein (?:batao|bolo)))\b/gi;
  const matches=Array.from(text.matchAll(pattern));
  if(!matches.length) return null;
  const last=matches.at(-1);
  const lang=({english:"en",hindi:"hi",hinglish:"mix"})[(last[1]||last[2]).toLowerCase()];
  return {lang,rest:text.replace(pattern," ").replace(/^[\s.,!?:]+|[\s.,!?:]+$/g,"").trim()};
}
async function send(value,internal=false,display=null) {
  let text=value.trim();
  if(!text||busy) return;
  const attribution=!internal && creatorReply(text);
  if(attribution) return localReply(text,{message:attribution});
  const change=internal?null:requestedLanguage(text);
  if(change) {
    language=change.lang;
    pinnedLanguage=true;
    if(!change.rest) {
      localReply(text,{message:tr("I’ll reply in English.","अब मैं हिंदी में जवाब दूँगा।","Ab main Hinglish mein jawab dunga.")});
      return;
    }
    // Do not reduce a qualified confirmation or edit to a bare command.
    if(!turn && !/^(yes|haan|no|confirm|place order|remove|clear|empty|delete|make it|set )/i.test(change.rest))
      text=change.rest;
  } else if(!internal&&!pinnedLanguage) detectLanguage(text);
  const digits=text.replace(/[०-९]/g,d=>String(d.charCodeAt(0)-2406));
  // Route a new named venue through normal search, keeping the cart and its bounds.
  const venue=/^(?:please )?(?:order from|menu for|show me the menu for|show|find) [a-z][\w &’'.-]*? \d{1,4}(?=[\s,.!?]|$)/i.test(digits);
  if(venue) {
    if(!search(digits)) return localReply(text,{message:"Please check the amount."});
    budgetFor="";
  }
  const ordinal=digits.toLowerCase().match(/^make (?:the )?(first|second|third) item ([1-9]\d?)[.!]?$/);
  let command=turn?chatCommand(digits):digits;
  if(ordinal) {
    const id=Object.keys(cart?.quantities||{})[["first","second","third"].indexOf(ordinal[1])];
    if(!id) return localReply(text,{message:"Which item in your cart should I change?"});
    command="set "+id+" to "+ordinal[2];
  }
  const result=opening(command);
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
  setCartOpen(false,false);
  welcome.remove();
  document.querySelectorAll(".action").forEach(b=>b.disabled=true);
  $("text").value="";
  say(display||(internal?translated(text):value.trim()),"mine");
  const trace=add($("log"),"details");
  trace.open=true;
  add(trace,"summary","Working…");
  $("log").scrollTop=$("log").scrollHeight;
  refresh();
  try {
    if(!token) token=(await api("eval/token",profile)).token;
    let body;
    if(venue) body={...search(digits),fresh:true};
    else if (turn) body={chat,action:"reply",text:command,turn};
    else if (chatCommand(command).toLowerCase()==="checkout" && cart && Object.keys(cart.quantities).length) {
      body={chat,action:"resume",text:"checkout",limits:limit?{max_total_paise:limit}:{}};
    } else body=search(query);
    if(Number.isSafeInteger(cart?.revision)) {
      body.displayed_revision=cart.revision;
      if(body.action==="search" && isCartEdit(command)) body.cart_edit=true;
    }
    if(Object.keys(votes).length) body.votes=votes;
    body.stream_text=true;
    if(body.action==="search" && /^(picks for me|what should i eat now)[.!?]*$/i.test(body.text))
      body.weather_city=profile.city;
    await stream(await api("genie/chat",body),trace);
    fresh=false;
  } catch(e) {
    trace.firstChild.textContent="Request interrupted";
    say(problem(e));
  } finally {
    if(token) {
      try {cart=await api("cart");}
      catch(e) {
        cart=null;ready=false;
        say(e.message==="guest_expired"||e.message==="401" ? problem(e) : "Cart unavailable. Check before retrying.");
      }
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
const mobileCart=matchMedia("(max-width:950px)");
function setCartOpen(open,restore=true) {
  const panel=$("panel");
  open=open && mobileCart.matches;
  panel.classList.toggle("open",open);
  $("bag").setAttribute("aria-expanded",String(open));
  document.querySelector("header").inert=open;
  document.querySelector(".room").inert=open;
  if(open) {
    panel.setAttribute("role","dialog");
    panel.setAttribute("aria-modal","true");
    $("close").focus();
  } else {
    panel.removeAttribute("role");
    panel.removeAttribute("aria-modal");
    if(restore && mobileCart.matches) $("bag").focus();
  }
}
$("bag").onclick=()=>setCartOpen(true);
$("close").onclick=()=>setCartOpen(false);
$("panel").addEventListener("keydown",e=>{
  if(e.key==="Escape" && $("panel").classList.contains("open")) setCartOpen(false);
});
mobileCart.addEventListener("change",()=>setCartOpen(false,false));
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
  $("feedback").textContent=mode==="limit"?"The saved budget asks for extra confirmation. An order limit blocks checkout above that amount, including fees. Saving starts a new search.":token&&!member?
    "Changing profile or signing in ends this demo session and clears its cart.":mode==="prefs"?"Saving restarts the conversation.":"";
  if(!$("modal").open) $("modal").showModal();
}
$("modal").onclose=()=>{$("password").value="";$("email").value="";};
$("dismiss").onclick=()=>$("modal").close();
$("account").onclick=()=>openForm(member?"prefs":"login");
$("switch").onclick=()=>openForm(mode==="login"?"signup":"login");
$("cap").onclick=()=>openForm("limit");
for(const id of ["prefs","edit"]) $(id).onclick=()=>openForm("prefs");
$("location").onclick=()=>{
  openForm("prefs");
  $("title").textContent="Delivery city & preferences";
  $("cities").focus();
};
$("demoInfo").onclick=()=>$("demoDetails").showModal();
$("closeDemo").onclick=()=>$("demoDetails").close();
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
        try {profile=await api("profile");member=true;readVotes();}
        catch(err) {forget();throw err;}
        if($("keepTab").checked) {
          try {sessionStorage.removeItem("twiggy.tracking");sessionStorage.setItem(tabKey,token);} catch {}
        }
        $("keepTab").checked=false;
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

// Dictation never calls send(). The user reviews the draft in the composer.
const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
let listening=null;
function stopAudio() {
  const old=listening;
  listening=null;
  old?.abort();
  window.speechSynthesis?.cancel();
  $("record").textContent="Start listening";
}
$("voice").onclick=()=>{
  $("speechLang").value=language==="en"?"en-IN":"hi-IN";
  $("audioNote").textContent=Recognition?"":"Dictation is unavailable in this browser. You can still type.";
  $("record").disabled=!Recognition;
  $("readBack").disabled=!window.speechSynthesis||!document.querySelector("#log .bubble:not(.mine)");
  $("audioBox").showModal();
};
$("endVoice").onclick=()=>$("audioBox").close();
$("audioBox").onclose=stopAudio;
$("record").onclick=()=>{
  if(listening) {stopAudio(); $("audioNote").textContent="Stopped."; return;}
  stopAudio();
  try {
    const mic=listening=new Recognition();
    mic.lang=$("speechLang").value;
    mic.interimResults=false;
    mic.onresult=e=>{
      if(listening!==mic || !$("audioBox").open) return;
      const draft=[$("text").value.trim(),e.results[0][0].transcript.trim()].filter(Boolean).join(" ");
      if(draft.length>500) { $("audioNote").textContent="Draft too long. Try a shorter phrase."; return; }
      $("text").value=draft;
      $("audioBox").close();
      $("text").focus();
    };
    mic.onerror=()=>{if(listening===mic) $("audioNote").textContent="No speech captured. Check microphone access or type instead.";};
    mic.onend=()=>{
      if(listening!==mic) return;
      listening=null;
      $("record").textContent="Start listening";
      if($("audioNote").textContent==="Listening…") $("audioNote").textContent="Stopped.";
    };
    mic.start();
    $("record").textContent="Stop listening";
    $("audioNote").textContent="Listening…";
  } catch { stopAudio(); $("audioNote").textContent="Couldn’t start dictation. Please type instead."; }
};
$("readBack").onclick=()=>{
  stopAudio();
  const last=Array.from(document.querySelectorAll("#log .bubble:not(.mine)")).pop();
  if(!last) return;
  const parts=[last.textContent];
  for(let el=last.nextElementSibling;el&&!el.classList.contains("bubble");el=el.nextElementSibling)
    if(el.matches("button.action:not(:disabled)")) parts.push(el.textContent);
  const speech=new SpeechSynthesisUtterance(parts.join(". "));
  speech.lang=$("speechLang").value;
  speech.onerror=()=>{$("audioNote").textContent="Playback unavailable. Try another language.";};
  $("audioNote").textContent="Select Done to stop playback.";
  window.speechSynthesis.speak(speech);
};

// The URL fragment is a temporary draft capability, never the host session.
let groupTurn=null, groupCode="", groupOwner=false, groupVersion=0, groupWorking=false;
function lockGroup(value) {
  groupWorking=value;
  for(const el of $("group").querySelectorAll("button")) el.disabled=value;
  $("merge").disabled=value||!groupVersion;
}
$("group").oncancel=e=>{if(groupWorking) e.preventDefault();};
$("exitGroup").onclick=()=>$("group").close();
$("copyUrl").onclick=async()=>{
  try {await navigator.clipboard.writeText($("shareUrl").value);$("groupStatus").textContent="Link copied.";}
  catch {$("shareUrl").select();$("groupStatus").textContent="Copy the selected link.";}
};
function hostGroup(action) {
  return api("genie/group/host",{action,chat,turn,code:groupCode,version:groupVersion});
}
async function openGroup(owner,code="") {
  if(busy||groupWorking) return;
  if(owner && groupOwner && groupTurn===turn) code=groupCode;
  groupTurn=turn;
  groupOwner=owner;
  groupCode=code;
  if(!code) $("shareUrl").value="";
  groupVersion=0;
  $("groupInfo").textContent=owner?
    "Share this menu for up to 10 minutes. Anyone with the link can add picks. Refresh before importing. Continuing chat ends the invitation.":
    "Choose from the host’s menu. Each tap adds one serving to a shared draft. The host reviews it before checkout. Check allergen labels for yourself.";
  $("invite").hidden=$("merge").hidden=$("revoke").hidden=!owner;
  $("picks").replaceChildren();
  $("group").showModal();
  await loadGroup();
}
async function loadGroup(index=null) {
  if(groupWorking) return;
  lockGroup(true);
  $("groupStatus").textContent="Updating…";
  try {
    if(groupOwner&&!groupCode) {
      groupCode=(await hostGroup("create")).code;
      $("shareUrl").value=location.origin+"/#group="+groupCode;
    }
    const pick=(i,version=groupVersion)=>api("genie/group/pick",{code:groupCode,index:i,version});
    let draft,notice="";
    try {draft=await pick(index);}
    catch(e) {
      // Only a definitive conflict guarantees that the append did not run.
      if(index===null || e.message!=="409") throw e;
      draft=await pick(null);
      notice="Basket changed. Review the latest picks. ";
      if(draft.version>groupVersion && draft.version<12 && draft.items[index]) {
        try {
          draft=await pick(index,draft.version);
          notice="Synced and added once. ";
        } catch(second) {
          if(second.message!=="409") throw second;
          draft=await pick(null);
          notice="Basket changed again. Your pick was not added. ";
        }
      }
    }
    groupVersion=draft.version;
    const list=$("picks");
    list.replaceChildren();
    add(list,"strong",draft.items[0].restaurant_name);
    let total=0;
    draft.items.forEach((item,i)=>{
      const row=add(list,"div","","line");
      add(row,"b",item.name+" · "+money(item.price_paise)+" × "+draft.counts[i]);
      const tags=item.allergens?.length?item.allergens.join(", "):"none listed";
      add(row,"small",[item.veg_type,item.jain_friendly?"Jain-friendly":"","Spice "+item.spice_level,"Allergens: "+tags].filter(Boolean).join(" · "));
      total+=draft.counts[i]*item.price_paise;
      if(groupVersion<12) add(row,"button","+ Add one","action").onclick=()=>loadGroup(i);
    });
    $("groupStatus").textContent=notice+groupVersion+" / 12 servings · "+money(total)+" before fees";
    $("merge").textContent="Add reviewed picks · "+money(total);
  } catch {
    groupVersion=0;
    $("picks").replaceChildren();
    // Keep the invitation on transient failures. Never recreate a shared draft silently.
    $("groupStatus").textContent="Refresh to check the basket before adding again. An expired link needs a new invitation.";
  } finally {lockGroup(false);}
}
$("refreshGroup").onclick=()=>loadGroup();
$("revoke").onclick=async()=>{
  lockGroup(true);
  try {await hostGroup("close"); groupCode=""; $("group").close();}
  catch {$("groupStatus").textContent="Could not verify closure. Please refresh.";}
  finally {lockGroup(false);}
};
$("merge").onclick=async()=>{
  if(busy||groupWorking||!groupVersion||!groupOwner) return;
  lockGroup(true);
  busy=true;refresh();
  try {
    const result=await hostGroup("import");
    say("Group basket: "+result.added+" of "+result.requested+" servings added. Review the cart before checkout.");
  } catch(e) {
    if(e.message==="409") {
      $("groupStatus").textContent="The draft, cart or menu changed. Refresh before trying again.";
      groupVersion=0;
      return;
    }
    say("Group import interrupted. Check the cart before retrying.");
  } finally {
    if(groupVersion) {
      groupCode="";
      $("group").close();
      document.querySelectorAll(".action").forEach(b=>b.disabled=true);
      turn="";ready=false;fresh=true;
      try {cart=token?await api("cart"):null;} catch {cart=null;say("Cart unavailable. Check before retrying.");}
      $("log").scrollTop=$("log").scrollHeight;
    }
    busy=false;refresh();lockGroup(false);
  }
};
const invitation=/^#group=([A-Za-z0-9_-]{32})$/.exec(location.hash);
async function restoreMember() {
  try {token=sessionStorage.getItem(tabKey)||"";} catch {return;}
  if(!token) return;
  busy=true;
  refresh();
  try {
    profile=await api("profile");
    member=true;
    readVotes();
    cart=await api("cart");
    try {
      const last=JSON.parse(sessionStorage.getItem("twiggy.tracking"));
      if(last && /^[a-f0-9-]{36}$/i.test(last.id) && stages.slice(0,4).some(([k])=>k===last.stage)) {
        welcome.remove();
        void followOrder(last.id,last.stage);
      }
    } catch {}
  } catch(e) {
    if(e.message==="401") say("Session expired. Please sign in again.");
    else {
      if(!member) token="";
      welcome.remove();
      say("Couldn’t load your account. Check the connection before retrying.");
      const retry=add($("log"),"button","Retry account recovery","action");
      retry.onclick=()=>{if(!busy && (member || !token)) {retry.remove();void restoreMember();}};
    }
  } finally {
    busy=false;
    refresh();
  }
}
if(invitation) void openGroup(false,invitation[1]);
else void restoreMember();
