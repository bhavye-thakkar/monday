"""Hinglish, Hindi and a little Gujarati, read as the English commands the rules already know ("Chrome kholo" -> "open Chrome").

A small grammar of Monday's own, not a translator: the whole sentence has to be one command (or several joined by "aur"), its verb one nobody
says by accident; anything else is None and goes where it went before (Jev, the chat: both read Hindi themselves). router.route() keeps the
English only when it is an exact command, so this can add a command and never change an English one. What is to be typed, searched, played or
remembered stays in the owner's own words and script. Self-check: python -m core.hinglish
"""
import re
from datetime import datetime, timedelta

from . import places

# Devanagari and Gujarati words -> how the grammar below spells them. Whole words only; any other word stays as it is (a song, a name).
SCRIPT = dict(p.split("=") for p in """
तुम=tum सकते=sakte सकती=sakti તમે=tame શકો=shako કેટલા=ketla
खोलो=kholo खोल=khol खोलना=kholna खोलिए=kholiye खोलें=kholo ओपन=open बंद=band बन्द=band क्लोज=close क्लोज़=close करो=karo करना=karna कर=kar कीजिए=kijiye
कीजिये=kijiye करें=karo दो=do देना=dena दे=de दीजिए=dijiye लो=lo ले=le लेना=lena चालू=chalu शुरू=shuru स्टार्ट=start चलाओ=chalao चला=chala चलाना=chalana चलाइए=chalao बजाओ=bajao
बजा=baja बजाना=bajana बजाइए=bajao लगाओ=lagao लगा=laga लगाना=lagana सुनाओ=sunao सुना=suna दिखाओ=dikhao दिखा=dikha रोको=roko रोक=rok रुको=ruko रुक=ruk जाओ=jao बस=bas
चुप=chup हो=ho रहो=raho पॉज़=pause पॉज=pause प्ले=play कम=kam ज़्यादा=zyada ज्यादा=zyada बढ़ाओ=badhao बढाओ=badhao बढ़ा=badha घटाओ=ghatao घटा=ghata तेज़=tez तेज=tez धीमा=dheema धीमी=dheemi आवाज़=awaaz आवाज=awaaz
वॉल्यूम=volume वॉल्युम=volume म्यूट=mute अनम्यूट=unmute गाना=gaana गाने=gaane गीत=geet संगीत=music म्यूजिक=music म्यूज़िक=music अगला=agla पिछला=pichla वीडियो=video विडियो=video को=ko का=ka की=ki के=ke
कि=ki पर=par पे=pe में=mein मे=mein से=se और=aur फिर=phir मुझे=mujhe मेरा=mera मेरी=meri मेरे=mere ज़रा=zara जरा=zara प्लीज=please प्लीज़=please यार=yaar भाई=bhai जी=ji ना=na अभी=abhi
तारीख=tareekh महीने=mahine रोज़ाना=rozana रोजाना=rozana प्रतिदिन=roz इतवार=itwar याद=yaad दिलाना=dilana दिला=dila दिलाओ=dilao दिलवाना=dilana कल=kal आज=aaj परसों=parso सुबह=subah सवेरे=savere दोपहर=dopahar शाम=shaam रात=raat बजे=baje बाद=baad मिनट=minute मिनिट=minute घंटे=ghante घंटा=ghanta
घण्टे=ghante सेकंड=second सेकेंड=second आधे=aadhe आधा=aadha साढ़े=saadhe साढे=saadhe सवा=sawa पौने=paune डेढ़=dedh डेढ=dedh ढाई=dhai रोज़=roz रोज=roz हर=har टाइमर=timer अलार्म=alarm रिमाइंडर=reminder
एक=ek तीन=teen चार=char पांच=paanch पाँच=paanch छह=chhe छः=chhe छे=chhe सात=saat आठ=aath नौ=nau दस=das ग्यारह=gyarah बारह=barah पंद्रह=pandrah बीस=bees तीस=tees
सोमवार=somvar मंगलवार=mangalvar बुधवार=budhvar गुरुवार=guruvar शुक्रवार=shukravar शनिवार=shanivar रविवार=ravivar
स्क्रीनशॉट=screenshot स्क्रीनशोट=screenshot स्क्रीन=screen खींचो=kheecho सर्च=search गूगल=google ढूंढो=dhoondo ढूँढो=dhoondo खोजो=khojo लिखो=likho लिख=likh टाइप=type स्क्रॉल=scroll नीचे=neeche ऊपर=upar वापस=wapas
पीछे=peeche जाओ=jao कंप्यूटर=computer कम्प्यूटर=computer लैपटॉप=laptop पीसी=PC लॉक=lock रीस्टार्ट=restart विंडो=window टैब=tab नया=naya नई=nayi छोटी=chhoti बड़ी=badi लाइट=light डार्क=dark मोड=mode
टाइम=time समय=samay क्या=kya है=hai हुआ=hua कितने=kitne बज=baj रहे=rahe हैं=hain भेजो=bhejo मत=mat नहीं=nahi क्यों=kyun कैसे=kaise कौन=kaun कब=kab कहाँ=kahan कहां=kahan
मंडे=monday मन्डे=monday मन्डें=monday
शॉपिंग=shopping लिस्ट=list ग्रोसरी=grocery डालो=daalo डाल=daal ऐड=add एड=add जोड़ो=jodo जोड़=jod हटाओ=hatao हटा=hata निकालो=nikalo निकाल=nikal
મારી=mari શોપિંગ=shopping લિસ્ટ=list લિસ્ટમાં=list_ma લિસ્ટમાંથી=list_mathi ઉમેરો=umero ઉમેરી=umeri નાખો=nakho નાખી=nakhi કાઢો=kadho બતાવો=batavo શું=shu છે=chhe એડ=add
क्रोम=Chrome यूट्यूब=YouTube युट्यूब=YouTube व्हाट्सएप=WhatsApp व्हाट्सऐप=WhatsApp वॉट्सऐप=WhatsApp वाट्सएप=WhatsApp नोटपैड=Notepad स्पॉटिफाई=Spotify स्पॉटीफाई=Spotify जीमेल=Gmail कैलकुलेटर=Calculator कैलक्यूलेटर=Calculator कैमरा=camera
वाईफाई=wifi वाइफाइ=wifi वाई-फाई=wifi ब्लूटूथ=bluetooth क्लिपबोर्ड=clipboard आखिरी=aakhri आख़िरी=aakhri नोट=note पढ़ो=padho पढो=padho माइक=mic साफ=saaf साफ़=saaf मैंने=maine किया=kiya વાઇફાઇ=wifi વાઈફાઈ=wifi બ્લૂટૂથ=bluetooth ક્લિપબોર્ડ=clipboard સેટિંગ્સ=settings सेटिंग्स=settings सेटिंग=settings डाउनलोड्स=downloads डाउनलोड=downloads फोल्डर=folder टेलीग्राम=Telegram इंस्टाग्राम=Instagram फेसबुक=Facebook वर्ड=Word एक्सेल=Excel ब्राउज़र=browser ब्राउजर=browser
ખોલો=kholo ખોલ=khol ખોલી=kholi ખોલજો=kholjo બંધ=bandh કરો=karo કર=kar કરી=kari દો=do આપો=aapo ચાલુ=chalu વગાડો=vagado વગાડ=vagado ચલાવો=chalavo લગાવો=lagao સંભળાવો=sambhlavo ગીત=geet ગીતો=geet ગાન=geet ગાયન=geet
અવાજ=awaaz વોલ્યુમ=volume વધારો=vadharo ઓછો=ochho ઓછું=ochhu ધીમો=dhimo રોકો=roko બસ=bas આગલું=aglu આગળનું=aglu બીજું=biju પાછલું=pachhlu પર=par માં=ma ને=ne મને=mane મારું=maru મારા=mara
તારીખે=tareekh તારીખ=tareekh મહિને=mahine દર=dar દરરોજ=roj રોજ=roj અડધા=aadha અડધો=aadha પરમદિવસે=parmdivse ટાઇમર=timer અલાર્મ=alarm કલાકે=kalak મિનિટનો=minute મિનિટનું=minute કલાકનો=kalak કલાકનું=kalak મૂકો=lagao મુકો=lagao સોમવાર=somvar સોમવારે=somvar મંગળવાર=mangalvar મંગળવારે=mangalvar બુધવાર=budhvar બુધવારે=budhvar ગુરુવાર=guruvar ગુરુવારે=guruvar ગુરૂવાર=guruvar ગુરૂવારે=guruvar શુક્રવાર=shukravar શુક્રવારે=shukravar શનિવાર=shanivar શનિવારે=shanivar રવિવાર=ravivar રવિવારે=ravivar યાદ=yaad કરાવજો=karavjo અપાવજો=apavjo દેવડાવજો=devdavjo કાલે=kale આજે=aaje સવારે=savare બપોરે=bapore સાંજે=saanje રાત્રે=ratre રાતે=ratre વાગ્યે=vagye વાગે=vagye મિનિટ=minute મિનિટમાં=minute_ma કલાક=kalak કલાકમાં=kalak_ma પછી=pachhi અડધો=adadho
સાડા=saadhe વાગ્યાનું=vagyanu વાગ્યાનો=vagyanu વાગ્યાની=vagyanu રિમાઇન્ડર=reminder રિમાઈન્ડર=reminder રિમાઇન્ડરને=reminder વાળું=vala વાળો=vala વાળી=vala वाला=wala वाली=wala वाले=wala સવા=sawa પોણા=paune એક=ek બે=be ત્રણ=tran ચાર=char પાંચ=paanch છ=chha સાત=saat આઠ=aath નવ=nav દસ=das અગિયાર=agiyar બાર=baar
સ્ક્રીનશોટ=screenshot લો=lo લઈ=lai પાડો=pado લખો=lakho શોધો=shodho સર્ચ=search ગૂગલ=google નીચે=neeche ઉપર=upar જાઓ=jao કમ્પ્યુટર=computer કોમ્પ્યુટર=computer લેપટોપ=laptop લૅપટૉપ=laptop પીસી=PC રીસ્ટાર્ટ=restart ફરી=phir ફરીથી=dobara દોબારા=dobara दोबारा=dobara दुबारा=dobara લોક=lock લાઇટ=light ડાર્ક=dark મોડ=mode અને=ane નહીં=nahi ના=na
ક્રોમ=Chrome યુટ્યુબ=YouTube યૂટ્યૂબ=YouTube વોટ્સએપ=WhatsApp વોટ્સએપ=WhatsApp નોટપેડ=Notepad સ્પોટીફાય=Spotify મંડે=monday મન્ડે=monday ટાઈમર=timer એલાર્મ=alarm
फोटो=photo फ़ोटो=photo तस्वीर=photo अगली=agli पिछली=pichli स्लाइड=slide स्लाइडशो=slideshow वॉलपेपर=wallpaper वालपेपर=wallpaper बदलो=badlo कविता=kavita कहानी=kahani निबंध=nibandh शुरु=shuru ईमेल=email बॉस=boss पत्र=patra
છેલ્લો=chhello છેલ્લી=chhelli છેલ્લું=chhellu ફોટો=photo ફોટા=photos સ્લાઇડ=slide આગળની=agli પાછળની=pichli વોલપેપર=wallpaper બદલો=badlo કઈ=kai નોટપેડમાં=notepad_ma કવિતા=kavita વાર્તા=varta નિબંધ=nibandh મારો=maro સેટિંગ=settings
फोन=phone फ़ोन=phone मोबाइल=mobile भेज=bhej पीडीएफ=pdf ફોન=phone મોબાઇલ=mobile ડાઉનલોડ=download મોકલો=moklo મોકલ=mokl મોકલી=mokli પીડીએફ=pdf
पिछले=pichle हफ्ते=hafte हफ़्ते=hafte हफ्ता=hafta हफ़्ता=hafta प्रिंट=print प्रिन्ट=print यह=yeh ये=ye इसको=isko इसे=ise दिवाली=diwali होली=holi कितनी=kitni ગયા=gaya ગઈ=gai અઠવાડિયાના=athvadiya_na અઠવાડિયાની=athvadiya_na મહિનાના=mahina_na મહિનાની=mahina_na ગઈકાલના=gaikal_na ગઈકાલની=gaikal_na આજના=aaj_na આજની=aaj_na પ્રિન્ટ=print પ્રિંટ=print દિવાળી=diwali દિવાળીના=diwali_na આને=aane આ=aa ફાઇલ=file ફાઈલ=file फाइल=file फ़ाइल=file
""".split())
_DIGITS = {ord(c): str(i % 10) for i, c in enumerate("०१२३४५६७८९૦૧૨૩૪૫૬૭૮૯")}

DO = r"(?:kar\s*(?:do|de|dena|dijiye|dijiyega)|karo|karna|kariye|kijiye|kijiega|karjo|kari\s+(?:do|de|dejo|aapo|apo|nakho)|kro|kardo|kar)"  # "karo", "kar do", Gujarati "kari do"
AUX = r"(?:\s*(?:do|de|dena|dijiye|dijiyega))"
OPEN = rf"(?:khol(?:o|na|iye|jo|je|do|{AUX[3:-1]})?|kholi\s+(?:do|de|dejo|aapo|apo|nakho)|open\s+{DO})"
CLOSE = rf"(?:(?:band|bandh|close)\s+{DO}|hatao|hata{AUX})"
START = rf"(?:(?:chalu|shuru|start|on)\s+{DO})"
PLAY = rf"(?:baja(?:o|na|{AUX[3:-1]})|vagad(?:o|jo|i\s+(?:do|de|aapo|apo))|play\s+{DO})"
RUN = rf"(?:chala(?:o|na|vo|vjo|{AUX[3:-1]})|laga(?:o|na|vo|{AUX[3:-1]}))"
HEAR = rf"(?:suna(?:o|na|{AUX[3:-1]})|sambhlavo|sambhlavi\s+do)"
STOP = rf"(?:rok(?:o|na|{AUX[3:-1]})|(?:band|bandh|pause|stop)\s+{DO}|roki\s+(?:do|aapo))"
TAKE = r"(?:lo|le\s*lo|lelo|lena|le\s+lena|lai\s+lo|kheecho|khincho|nikalo|pado|maro)"
WRITE = rf"(?:likh(?:o|na|{AUX[3:-1]})|lakho|lakhjo|lakhi\s+(?:do|aapo|nakho)|type\s+{DO})"
FIND = rf"(?:(?:search|google)\s+{DO}|dh?(?:oo|u|oon)n?dh?o|dhoond{AUX}|dhund{AUX}|khojo|shodho|shodhi\s+(?:do|aapo))"
UP = rf"(?:badha(?:o|na|{AUX[3:-1]})|vadhar(?:o|jo|i\s+(?:do|aapo))|(?:zyada|jyada|jada|tez|upar|up|vadhu|vadhare)\s+{DO})"
DOWN = rf"(?:ghata(?:o|na|do|{AUX[3:-1]})|ghatado|(?:kam|dheem[aie]|dheere|dhimo|dhimi|ochh?[oui]|neeche|niche|down)\s+{DO})"
REMIND = r"(?:yaad\s+(?:dila(?:na|o|ye|iye|iyega|\s*do|\s*de|\s*dena)|dilwa(?:na|o|\s*do|\s*dena)|kara(?:na|o|vj[oe]|vo|\s*do)|karwa(?:na|o|\s*do)|apavj[oe]|apavo|devdavjo|devdavo)|remind\s+" + DO + ")"
IN = r"(?:pe|par|per|pr|upar|mein|me|main|ma)"  # on / in
MUSIC = r"(?:(?:koi|kuch|kuchh|kai|kaik|thod[aeiou])\s+(?:s[aei]\s+)?)?(?:(?:achha|accha|acha|sara|saru|ek)\s+)?(?:gaana|gana|gaane|gane|songs?|music|geet|gito|sangeet)"
BIT = r"(?:(?:thod[aeiou]|zara|jara|halk[aei])(?:\s+s[aei])?)"  # a bit: one step, as "turn it down a bit" is
LIT = rf"(?:(?:{BIT}\s+)?(?:screen\s+(?:ki|ni)\s+)?(?:brightness|roshni)(?:\s+(?:ko|ne))?(?:\s+{BIT})?)"
VOL = rf"(?:(?:{BIT}\s+)?(?:awaaz|awaz|avaaz|avaj|awaj|aawaz|aavaj|volume|sound)(?:\s+(?:ko|ne))?(?:\s+{BIT})?)"
PC = r"(?:(?:my|mera|meri|mere|maru|mara|maara|maro|apna|ye|yeh|pura)\s+)?(?:computer|pc|laptop|system)(?:\s+(?:ko|ne))?"
SITES = r"(?:youtube|yt|google|spotify|amazon|flipkart|gmail|github|wikipedia|netflix|bing|maps)"
_APPS = re.compile(r"(?:chrome|brave|edge|firefox|browser|notepad|calculator|camera|whatsapp|telegram|spotify|youtube|gmail|settings?|word|excel|powerpoint|"
                   r"vs\s?code|code|terminal|explorer|paint|discord|slack|teams|zoom|capcut|vlc|instagram|facebook|cursor|obsidian)", re.I)  # "Chrome chalao" is open, "Kesariya chalao" is play

# Said in a question, a story or a refusal, never in an order this grammar takes: with one of these left in a name, it is no command
_NOT = re.compile(r"\b(?:hai|hain|ho|hu|hoon|hun|tha|thi|the|thay|chhe|che|kya|kyun|kyu|kyon|kyo|kaise|kaisa|kaisi|kaun|kon|kab|kahan|kaha|kisne|kisko|kitn[aei]|"
                  r"nahi|nahin|nai|nathi|mat|na|ne|maine|usne|tune|tumne|humne|main|mai|hum|woh|wo|vo|gaya|gayi|gaye|raha|rahi|rahe|diya|diye|liya|bola|bolo|kaha|"
                  r"agar|lekin|kyunki|toh|to|sakta|sakte|sakti|chahiye|pasand|shu|su|kem|karke|karta|karte|the|and|is|are|do|don't|open|close|translate|mean|means|"
                  r"what|how|why|say|said|tell|write|about)\b", re.I)
_LEAD = re.compile(r"^(?:(?:(?:good\s+(?:night|morning|evening)|shubh\s+raa?tri|bye|thanks|thank\s+you|shukriya|dhanyava?a?d)(?!.*\b(?:likh\w*|type|baja\w*|vaga\w*|chala\w*|suna\w*|laga\w*|search|google|dhoondh\w*|note|message|msg|bhej\w*)\b)|are|arre|arey|oye|suno|sun|hey|ok|okay|acha|accha|achha|chal|chalo|monday|please|pls|plz|zara|jara|bhai|yaar|dost|abhi|jaldi(?:\s+se)?|ek\s+baar|"
                   r"mujhe|mane|mere\s+liye|mara\s+mate|haan|ha|ab|have)[\s,]+)+", re.I)
_TAIL = re.compile(r"(?:[\s,]+(?:na|ne|ji|please|pls|plz|yaar|bhai|zara|jara|abhi|jaldi(?:\s+se)?|dost|monday|ab|have|mere\s+liye))+$", re.I)
_AND = re.compile(r"\s+(?:aur(?:\s+(?:phir|fir))?|phir|fir|ane(?:\s+pachh?i)?|and(?:\s+then)?|then)\s+", re.I)

_NUM = {w: n for n, ws in enumerate(("", "ek", "do be", "teen tin tran", "char chaar", "paanch panch", "chhe chhah chha che chah", "saat sat", "aath ath", "nau nav no",
                                     "das dus", "gyarah gyara agiyar", "barah bara baar"), 0) for w in ws.split()}
_NUM.update({"pandrah": 15, "pandra": 15, "bees": 20, "vis": 20, "pachees": 25, "tees": 30, "tis": 30, "chalis": 40, "pachas": 50})
_N = r"(?:\d{1,3}|" + "|".join(sorted(_NUM, key=len, reverse=True)) + ")"
_UNIT = r"(?P<unit>minute?s?|minat|min|ghante|ghanta|ghanto|kalak|hours?|seconds?|sekand)(?:_ma)?"
_LATER = r"(?:ke\s+baad|baad|bad|mein|me|ma|pachh?i|_ma)"
DUR = re.compile(rf"\b(?:(?P<half>aadh[ae]|adadh[aoi]|half)|(?P<x>dedh|dodh|dhai|adhi)|(?P<h>saa?dh?[ea])\s+(?P<hn>{_N})|(?P<n>{_N}))\s+{_UNIT}\b", re.I)
_DAYS = {"somvar": "Monday", "mangalvar": "Tuesday", "budhvar": "Wednesday", "guruvar": "Thursday", "shukravar": "Friday", "shanivar": "Saturday", "ravivar": "Sunday",
         "somwar": "Monday", "mangalwar": "Tuesday", "budhwar": "Wednesday", "guruwar": "Thursday", "shukrawar": "Friday", "shaniwar": "Saturday", "raviwar": "Sunday", "itwar": "Sunday", "weekend": "Saturday",
         **{x.lower(): x for x in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")}}  # ("mujhe friday ko shaam 5 baje yaad dilana" was set for tomorrow, 2026-12-26)
_PART = {"subah": "am", "subha": "am", "savere": "am", "savare": "am", "sawere": "am", "dopahar": "noon", "dopehar": "noon", "bapore": "noon", "shaam": "pm", "sham": "pm", "saanje": "pm", "sanje": "pm",
         "raat": "night", "rat": "night", "ratre": "night", "rate": "night"}
_PART_ALONE = {"am": "morning", "noon": "afternoon", "pm": "evening", "night": "night"}
_KO = r"(?:\s+(?:ko|ke|ka|ki|mein|me|ne|na|pe|par)\b)?"
WHEN = re.compile(rf"\b(?:(?P<every>(?:har|dar)\s+(?:haft[ea]\s+(?:k[aei]\s+)?)?(?:roz|din|weekday|working\s+day|{'|'.join(_DAYS)})|som[vw]ar\s+se\s+shukra[vw]ar(?:\s+tak)?|har\s?roz|roz(?:ana)?|daily|dar\s?roj|roj|(?:har|dar)(?=\s+(?:{'|'.join(_PART)})\b))\b{_KO}\s*)?"
                  rf"(?:(?:(?P<nx>agl[ae]|aavt[aei]|next)\s+(?=(?:{'|'.join(_DAYS)})\b))?(?P<day>agle\s+hafte|kal|kale|aaj|aaje|parso|parson|parmdivse|{'|'.join(_DAYS)})\b{_KO}\s*)?"
                  rf"(?:(?P<part>{'|'.join(_PART)})\b{_KO}\s*)?"
                  rf"(?:(?:(?P<frac>saa?dh?[ea]|sawa|sava|paune|pona|pone)\s+)?(?P<clock>\d{{1,2}}(?:[:.]\d{{2}})?|dedh|dhai|{_N})\s*(?:baje|bje|vagye|vage|vagya|vaage){_KO})?", re.I)


SHOW = rf"(?:{OPEN}|dikha(?:o|iye|na|{AUX[3:-1]})|bata(?:o|iye|vo|vjo|{AUX[3:-1]})|batavi\s+(?:do|aapo))"
MY = r"(?:(?:mer[aei]|mar[aiou]|apn[aei]|hamar[aei])\s+)?"
LAST = r"(?:last|latest|aakh?iri|aakhri|akhri|akhiri|chh?ell?[aoiu]|pichh?l[aei])"
CHANGE = rf"(?:badlo|badal(?:o|na|{AUX[3:-1]})|badli\s+(?:do|nakho|aapo)|(?:change|set)\s+{DO})"


def roman(text):
    """The words as the grammar reads them, one for one: Devanagari and Gujarati words it knows in Roman letters, digits as digits."""
    out = []
    for w in str(text or "").translate(_DIGITS).split():
        core = w.strip(".,!?।\"'“”‘’…")
        out.append(SCRIPT.get(core, core))
    return out


# The day of the month, once or each month: "5 tareekh ko", "har mahine 5 tareekh ko subah 9 baje"
_MONTHS = ("janvari|january|jan farvari|february|feb march april|aprail may june|joon julai|july agast|august sitambar|september aktubar|october navambar|november disambar|december").split()
_TAREEKH = re.compile(rf"\b(?P<har>(?:har|dar)\s+(?:mahine|mahina|maheene|month|saal|sal|varshe)(?:\s+(?:ki|ke|ko|ni|ne))?\s+)?(?:(?P<n>[12]?\d|3[01])\s*(?:(?:tareekh|taareekh|tarikh|tarik)e?|(?P<mon>{'|'.join(_MONTHS)})(?:\s+(?P<y>20\d\d))?)|"
                      rf"(?P<last>(?:har\s+)?mahine\s+k[ei]\s+(?:aakhri|akhri|last)\s+din))\b{_KO}\s*", re.I)
_GAP = re.compile(rf"\b(?:har|dar)\s+(?:(?P<n>{_N}|aadhe|aadha)\s+)?(?:(?P<h>ghante|ghanta|kalak|hours?)|minute?s?|min)\b(?:\s+(?:mein|me|ma|ko|par|pe)\b)?", re.I)  # "har do ghante", "har 30 minute mein"
# A time word no rule above read, still standing beside the time that was: the reminder isn't set for another time than was asked, core/remind.py says so
UNSURE = "at a time I can't read"
_LEFT = re.compile(rf"\b(?:har|dar|roz|roj|rozana|baje|vagye|vage|tareekh|tarikh)\b|^\s*(?:aur|ane|ya|se)\b|\b(?:kal|parso|aaj)\s+(?:ya|aur)\b|\b(?:{'|'.join(_DAYS)})\s+(?:se|aur|ya)\b|\bse\s+pehle\b|"
                   rf"\bagle\s+(?:hafte|mahine|saal)\b|\b(?:do|teen|char|chaar|\d+)\s+baar\b|\b\d{{1,2}}\s+(?:{'|'.join(_MONTHS)})\b|^\s*(?:{'|'.join(_DAYS)})\s+ko\b", re.I)
_NO_TIME = re.compile(rf"{_LEFT.pattern}|\b(?:ke\s+baad|pachh?i|jab|jyare|mahine|hafte|weekend)\b", re.I)


MONTH_NAMES = "January February March April May June July August September October November December".split()


def _clock(m):
    """A WHEN match's time -> "7 am", "5:30 pm", or None. The part of the day decides am or pm; without it, whoever sets the reminder does."""
    c, frac = (m["clock"] or "").lower(), (m["frac"] or "").lower()  # (a sentence's first word has a capital: "Das baje …")
    if not c:
        return None
    h, mi = (1, 30) if c == "dedh" else (2, 30) if c == "dhai" else map(int, re.split(r"[:.]", c)) if re.search(r"[:.]", c) else (int(c) if c.isdigit() else _NUM[c], 0)
    f = frac[:2]
    h, mi = (h, 30) if f == "sa" and frac[:3] in ("saa", "sad") else (h, 15) if f == "sa" else (h - 1 or 12, 45) if f == "pa" or f == "po" else (h, mi)
    if h > 24 or mi > 59:
        return None
    part = _PART.get((m["part"] or "").lower())
    if h > 12 or not part:
        return f"at {h}:{mi:02d}" if mi or h > 12 else f"at {h}"
    half = {"am": "am", "pm": "pm", "noon": "am" if h in (10, 11) else "pm", "night": "am" if h == 12 or h <= 4 else "pm"}[part]
    return f"at {h}:{mi:02d} {half}" if mi else f"at {h} {half}"


def when(text, now=None):
    """The first time phrase in `text` -> (in English, where it starts, where it ends), or None."""
    m = _GAP.search(text)
    if m:
        n, unit = (m["n"] or "").lower(), "hour" if m["h"] else "minute"
        if n.startswith("aadh"):
            return "every 30 minutes", m.start(), m.end()
        n = int(n) if n.isdigit() else _NUM.get(n, 1)
        return f"every {unit}" if n == 1 else f"every {n} {unit}s", m.start(), m.end()
    m = _TAREEKH.search(text)
    if m and m["n"] != "0":
        n, rest = int(m["n"] or 31), WHEN.match(text, m.end())  # (the clock said right after it)
        clock = _clock(rest) if rest and rest["clock"] and not rest["day"] and not rest["every"] else None
        nth = f"{n}{'th' if 10 < n < 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
        if m["last"]:
            said = f"on the last day of {'every' if m['last'].lower().startswith('har') else 'the'} month"
        elif m["mon"]:
            said = f"{'every year ' if m['har'] else ''}on {n} {MONTH_NAMES[next(i for i, x in enumerate(_MONTHS) if m['mon'].lower() in x.split('|'))]}{' ' + m['y'] if m['y'] else ''}"
        else:
            said = f"every month on the {nth}" if m["har"] and not re.search(r"saal|sal|varshe", m["har"], re.I) else f"on the {nth}"
        return f"{said} {clock}" if clock else said, m.start(), rest.end() if clock else m.end()
    for m in DUR.finditer(text):
        later = re.match(rf"\s*{_LATER}\b", text[m.end():])
        if not (later or m.group(0).endswith("_ma")):
            continue
        return f"in {_lasts(m)}", m.start(), m.end() + (later.end() if later else 0)
    best = max((m for m in WHEN.finditer(text) if m.group(0).strip()), key=lambda m: len(m.group(0)), default=None)
    if best is None or best["frac"] and not best["clock"]:
        return None
    day, part, clock, every = (best["day"] or "").lower(), _PART.get((best["part"] or "").lower()), _clock(best), (best["every"] or "").lower()
    if best["clock"] and not clock:
        return None
    if day.startswith("par"):
        d = datetime.fromtimestamp(now) if now else datetime.now()
        d += timedelta(days=2)
        said = [f"on {d.day} {d.strftime('%B')}"]
    else:
        said = [{"kal": "tomorrow", "kale": "tomorrow", "aaj": "today", "aaje": "today"}.get(day) or ("next week" if day.startswith("agle") else "") or (f"{'next' if best['nx'] else 'on'} {_DAYS[day]}" if day in _DAYS else "")]
    if every:
        d = "weekend" if "weekend" in every else "weekday" if re.search(r"weekday|working| se ", every) else next((v for k, v in _DAYS.items() if k in every), None)
        said = [f"every {d or 'day'}"]
    if clock:
        if part == "night" and said[0] == "today" and clock.endswith("am"):  # ("aaj raat 12 baje": the midnight to come)
            said[0] = "tonight"
        said.append(clock)
    elif part:
        said = ["tonight" if part == "night" else f"this {_PART_ALONE[part]}"] if said[0] in ("today", "") else ["every" if said[0] == "every day" else said[0], _PART_ALONE[part]]  # ("every day morning" was no time to the reminders)
    return " ".join(x for x in said if x), best.start(), best.end()


def _lasts(m):
    """A DUR match -> "10 minutes", "90 minutes"."""
    u = m["unit"].lower()
    unit = 60 if u[0] in "gkh" else 1 if u[0] == "m" else 0
    n = 0.5 if m["half"] else {"de": 1.5, "do": 1.5, "dh": 2.5, "ad": 2.5}[m["x"][:2].lower()] if m["x"] else None
    if n is None:
        w = (m["hn"] or m["n"]).lower()
        n = (int(w) if w.isdigit() else _NUM[w]) + (0.5 if m["h"] else 0)
    if not unit:
        return f"{int(n) or 30} seconds"
    return f"{int(n * unit)} minutes" if unit == 1 or n != int(n) else f"{int(n)} hour{'s' if n != 1 else ''}"


def english(text, now=None):
    """The owner's Hinglish / Hindi / Gujarati command in the English the rules read, or None: it isn't one, or not surely."""
    raw = re.sub(r"\b(\d{1,2})\s([0-5]\d)(?=\s*(?:baje|bje|vagye|vage|vagya|vaage)\b)", r"\1:\2", re.sub(r"\s+", " ", str(text or "")).strip(), flags=re.I)  # ("subah 6 30 baje uthao")
    raw = re.sub(r"\b(\d{1,2})[: ]([0-5]\d)(?=\s+(?:ka|ko|pe|par|nu|no)\s+(?:alarm|reminder|uth|jag|yaad))", r"\1:\2 baje", raw, flags=re.I)  # ("kal 6:30 ka alarm lagao")
    if raw.endswith("?") and raw.rstrip("? "):  # ("gaana band karu?" asks whether to: never done. "laptop slow kyun hai?" is a question in English too)
        en = english(raw.rstrip("? "), now)
        if en and re.match(r"(?:what|why|how|which|when|where|who|say\s+that\s+again)\b", en):
            return en
    if not raw or len(raw) > 240 or raw.rstrip().endswith("?") and not re.search(r"\b(?:time|baje|samay|vagya)\b|समय|टाइम|बजे|વાગ્યા", raw, re.I):
        return None
    words, said = raw.split(), roman(raw)
    if re.search(r"[\"“”]", raw) and not re.search(rf"{WRITE}\W*$", " ".join(said), re.I):
        return None  # (quoted words are what is spoken about, not an order; to be typed, they may be)
    cut = [i for i, w in enumerate(said) if _AND.fullmatch(f" {w} ")]
    parts, at = [], 0
    for i in [*cut, len(said)]:
        if i > at:
            parts.append(_one(words[at:i], said[at:i], now))
        at = i + 1
    several = len(parts) > 1 and all(parts) and not any(p.startswith(("remind", "stop", "what")) and p != "what time is it" for p in parts)
    return " and ".join(parts) if several else _one(words, said, now)  # ("tera aur mera bajao": one song's words)


def _one(words, said, now):
    """One command -> its English, or None. `words`: as the owner said them; `said`: the same, as roman() reads them."""
    line = " ".join(said)
    a = _LEAD.match(line)
    a = a.end() if a else 0
    b = _TAIL.search(line, a)
    b = b.start() if b else len(line)
    c = line[a:b]
    if not c:
        return None
    off = re.search(rf"\s(?P<v>[a-z]{{2,}}?)(?:na|vanu|vu)\s+(?:band|bandh)\s+{DO}$", c, re.I)  # "har subah mera mail check karna band karo": what is done daily, ended (it was set a second time, 2026-12-28)
    if off:
        n = line[:a + off.start("v")].count(" ")
        did = _one([*words[:n], f"{off['v']}o"], [*said[:n], f"{off['v']}o"], now)
        if did and re.match(r"check|open|make|research|tell\s+me|.*\severy\s", did):
            verb, _, rest = did.partition(" ")
            return f"stop {verb[:-1] if verb.endswith('e') else verb}ing {rest}"
    w = when(c, now)
    if w and w[0].startswith("tomorrow") and re.fullmatch(rf"\W*(?:(?:mera|mara|maru)\s+)?alarm\s+(?:ko\s+)?(?:band|bandh|cancel|off)\s+{DO}", c[:w[1]] + c[w[2]:], re.I):
        return "cancel the alarm for tomorrow"
    day = w and re.fullmatch(r"(?:(every(?:\s+\w+)?|tomorrow|this)\s+)?(morning|afternoon|evening|night|tonight)|(tomorrow)", w[0])  # ("kal subah chrome kholo" opened a program of that name, 2026-12-28)
    at = f"{ {'this': 'today', 'every': 'every day'}.get(day[1], day[1]) or day[3] or 'today'} at {({'afternoon': '3 pm', 'evening': '6 pm', 'night': '8 pm', 'tonight': '8 pm'}).get(day[2], '9 am')}" if day else w and w[0]
    if w and re.search(r"\bat\s+\d|^in\s|^every\s+(?:hour|\d+\s+(?:hour|minute)s)$", at) and not re.search(r"\b(?:k[aei]|n[aiou])\W*$", c[:w[2]], re.I) and not re.match(r"\s*(?:wa+l[aei]|k[aei]|n[aiou]|tak|sudhi|se)\b", c[w[2]:], re.I):  # "6 baje lofi bajao", "Chrome 10 minute baad band karo": a command and its time
        i, j = len((line[:a] + c[:w[1]]).split()), len((line[:a] + c[:w[2]]).split())
        did = _one(words[:i] + words[j:], said[:i] + said[j:], now)
        if did and (not day or not re.match(r"shut|restart|put" if w[0].startswith("every") else r"shut|restart|put|play", did)) and re.match(r"(?:open|close|play|pause|mute|unmute|lock|stop\s+the|shut\s+down\s+my|restart\s+my|put\s+the\s+PC|check\s+my\s+mail|tell\s+me\s+the\s+news|research|make\s+a\s+whiteboard)\b", did):
            return f"{did} {at}"
    first = re.fullmatch(rf"({OPEN}|{CLOSE}|{PLAY}|{START})\s+(\S.*)", c, re.I)  # "kholo Chrome", "band karo Chrome": the verb said first
    shift = None
    if first and not re.fullmatch(rf".*(?:{OPEN}|{CLOSE}|{PLAY}|{RUN}|{START})", first[2], re.I):
        shift, c = first.start(2), f"{first[2]} {first[1]}"

    def own(m, g):
        """What a group caught, in the owner's own words and script."""
        i, j = m.start(g) + a + (shift or 0), m.end(g) + a + (shift or 0)
        n0, n1 = line[:i].count(" "), line[:j].count(" ")
        return " ".join(words[n0:n1 + 1]).strip(" .,!?।\"'“”")

    def name(x):
        """An app, a site or a song's words: never a piece of another sentence. "mera / meri" is "my"."""
        x = re.sub(r"^(?:ye|yeh|is|isko|isse|aa|aane)$", "this", re.sub(r"\s+(?:ko|ka|ki|ke|ne)$", "", x.strip()), flags=re.I)
        x = re.sub(r"^(?:mer[aei]|mar[aiu]|apn[aei])\s+", "my ", x, flags=re.I)
        return x if x and len(x.split()) <= 5 and not _NOT.search(x) and not re.search(r"[\"“”]", x) else None

    def m(rx):
        return re.fullmatch(rx, c, re.I)

    if (x := m(rf"(?P<x>\S.*?)\s+(?:ko\s+|se\s+|_ma\s+)?(?:connect|link)\s+{DO}") or m(r"(?:kya\s+)?(?P<is>)(?P<x>\S.*?)\s+connected\s+(?:hai|hain|he|chhe|che)(?:\s+(?:kya|kyaa))?")):  # a connector by its name (core/mcphub.py)
        from .mcphub import preset
        if e := preset(re.sub(r"^(?:mera|meri|mere|apna|maru|mari)\s+", "", x["x"], flags=re.I)):
            return f"is {e['title']} connected" if "is" in x.groupdict() else f"connect {e['title']}"
    # what today's features are called (2026-12-28): the owner's mail, the news, research, a whiteboard
    if m(rf"(?:(?:mer[aei]|mar[aiu]|apn[aei])\s+)?(?:nay[aei]\s+)?(?:e-?mails?|mails?|inbox)\s+(?:check\s+{DO}|{SHOW}|{OPEN})"):
        return "check my mail"
    if m(rf"(?:(?:aaj|aa?je|taa?za)\s+(?:(?:ki|ka|ke|na|ni)\s+)?)?(?:news|khabar(?:e+i?n?)?|samachar)\s+(?:{SHOW}|{HEAR}|batao|bata\s+do|kaho|kahe)"):
        return "tell me the news"
    if x := m(rf"(?P<x>\S.*?)\s+(?:pe|par|ke\s+(?:baa?re\s+(?:mein|me)|upar)|ka|ki|vishe|upar|_ma)\s+(?P<deep>detail(?:ed)?\s+(?:mein\s+|me\s+|_ma\s+)?)?research\s+{DO}"):
        return f"research {own(x, 'x')}{' in detail' if x['deep'] else ''}"
    if x := m(r"(?P<x>\S.*?)\s+(?:pe|par|ke\s+(?:baa?re\s+(?:mein|me)|liye|upar)|ka|ki|n[uoi]|vishe|_ma)\s+(?:ek\s+)?(?:white\s?board|mind\s?map)\s+(?:bana\w*(?:\s+(?:do|de|dena|dijiye|aapo))?|draw\s+karo?)"):
        return f"make a whiteboard about {own(x, 'x')}"

    # what is on, and the short ones
    if m(rf"(?:(?:sab\s+)?band\s+{DO}|bandh\s+{DO}|ruko|ruk\s*(?:jao|ja)|roko|rok{AUX}|bas(?:\s+(?:{DO}))|raho?\s+do|rehne\s+do|raheva\s+do|stop\s+{DO}|cancel\s+{DO})"):
        return "stop"
    if m(r"chup(?:\s+(?:ho\s*ja(?:o)?|raho|kar\s*o?))?"):
        return "be quiet"
    if x := m(r"(?:abhi\s+)?(?P<x>[a-z]{2,}(?:\s+[a-z]+){0,2})\s+(?:mein|me|ma|_ma)\s+(?:abhi\s+)?(?:kitne\s+baje\s+(?:hai|hain|he)|(?:time|samay)\s+kya\s+(?:hua\s+)?hai|kya\s+time\s+(?:hua\s+)?hai|ketla\s+vagya(?:\s+chhe|\s+che)?)"):
        return f"what time is it in {x['x']}"  # (a place the time zones don't know isn't exact: router.route leaves it to Jev)
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<d>aaj|aaje|kal|kale)\s+(?:(?:maine|humne|me|ame)\s+)?(?:kya(?:\s+kya)?(?:\s+kaam)?\s+ki(?:ya|ye)|shu(?:\s+shu)?\s+karyu)(?:\s+(?:hai|tha|hatu))?"):
        return f"what did I do {'today' if x['d'].lower().startswith('aaj') else 'yesterday'}"
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<d>aaj|aaje|kal|kale|is\s+hafte)\s+(?:(?:maine|humne|me|ame)\s+)?(?:kya(?:\s+kya)?|shu(?:\s+shu)?)\s+download\s+(?:ki(?:ya|ye)|karyu)(?:\s+(?:hai|tha|hatu))?"):
        return f"what did I download {'today' if x['d'].lower().startswith('aaj') else 'this week' if x['d'].lower().startswith('is') else 'yesterday'}"
    if x := m(r"(?:mera\s+|meri\s+|mari\s+|maru\s+)?(?P<x>anti\s?virus|firewall)\s+(?:chalu|on|chal\s+rah[ai]|kaam\s+kar\s+rah[ai])\s+(?:hai|he|chhe|che)(?:\s+(?:kya|ke\s+nahi|ki\s+nahi))?"):
        return f"is my {re.sub(chr(32), '', x['x'].lower())} on"
    # told when something happens on this PC (remind.when_asked)
    tell, once = r"(?:(?:mujhe|muje|mane)\s+)?(?:bata(?:na|o|\s*do|\s*dena)|bol(?:na|o)|kehna|yaad\s+dila(?:na|o)|kahejo|janavjo|kejo)", r"(?:ho|thai|aa)\s*(?:jaye|jaaye|jae|jay|jaye\s+tab|gaya)?\s*(?:to|tab|toh|tyare)"
    if x := m(rf"(?:(?:jab|jyare)\s+)?(?:(?:meri|mera|mari|maru)\s+)?battery\s+(?P<n>\d{{1,3}})\s*(?:%|percent|pe|par|taka)*\s+(?:{once}|pahunche\s+to|aaye\s+to)\s+{tell}"):
        return f"tell me when my battery is at {x['n']} percent"
    if m(rf"(?:(?:jab|jyare)\s+)?(?:(?:meri|mera|mari|maru)\s+)?(?:battery|laptop)\s+(?:full|charge)\s+{once}\s+{tell}"):
        return "tell me when my battery is full"
    if m(rf"(?:(?:jab|jyare)\s+)?download\s+(?:complete\s+|khatam\s+|poora\s+|pura\s+|finish\s+)?{once}\s+{tell}"):
        return "tell me when the download is done"
    # the text selected in the program in front (router.this_text)
    this = r"(?:(?:is|iss|isko|ise|isse|ye|yeh|aa|aane|aa_ne)(?:\s+(?P<sel>(?:selected\s+)?(?:text|line|paragraph|sentence|word)))?(?:\s+(?:ko|ne|ka|ki|nu|no))?)"
    if x := m(rf"{this}\s+(?P<l>english|hindi|gujarati|marathi|tamil|punjabi|bengali|urdu)\s+(?:mein|me|main|ma|_ma)\s+(?:translate\s+{DO}|anuvad\s+{DO}|likho|badlo)"):
        return f"translate this{' text' if x['sel'] else ''} to {x['l'].capitalize()}"
    if x := m(rf"{this}\s+(?:translate\s+{DO}|anuvad\s+{DO})"):
        return f"translate this{' text' if x['sel'] else ''}"
    if x := m(rf"{this}\s+(?P<h>chhota|chota|short|lamba|simple|aasan|asaan|polite|formal|professional)\s+(?:{DO}|bana\s*o|banao|banavo)"):
        return f"make this{' text' if x['sel'] else ''} " + {"chhota": "shorter", "chota": "shorter", "short": "shorter", "lamba": "longer", "aasan": "simpler", "asaan": "simpler", "simple": "simpler"}.get(x["h"].lower(), x["h"].lower())
    if x := m(rf"(?:(?:is|iss|iski|iska|aani|aana)\s+)?(?P<w>spelling|grammar)\s+(?:mistakes?\s+)?(?:theek|thik|sahi|correct|sudhar|fix)\s*(?:{DO}|o)"):
        return f"fix the {x['w'].lower()}"
    till = r"(?:(?P<h>\d{1,2}(?::\d{2})?)\s+(?:baje|vagya)|(?P<n>\d{1,3}|ek|do|teen)\s+(?P<u>ghante|ghanta|kalak|minute|minat))\s+(?:tak|sudhi|ke\s+liye|mate)"
    if x := m(rf"{till}\s+(?:(?:saare|saari|sab|mere|meri|mari)\s+)*notifications?\s+(?:{STOP}|{CLOSE})") or m(rf"(?:(?:saare|saari|sab|mere|meri|mari)\s+)*notifications?\s+{till}\s+(?:{STOP}|{CLOSE})"):
        n = {"ek": "1", "do": "2", "teen": "3"}.get((x["n"] or "").lower(), x["n"])
        return "stop notifications " + (f"until {x['h']}" if x["h"] else f"for {n} {'minute' if x['u'].lower().startswith('min') else 'hour'}{'' if n == '1' else 's'}")
    if m(r"(?:mera\s+|mari\s+|maru\s+)?mic(?:rophone)?\s+(?:chal\s+raha|(?:theek\s+se\s+)?kaam\s+kar\s+raha|chalu)\s+(?:hai|he)(?:\s+kya)?"):
        return "is my mic working"
    if m(r"(?:mera\s+|meri\s+|maru\s+)?(?:last|aakhri|akhri|chhell[ou]|pichhl[ai])\s+note\s+(?:padho|padh\s*do|sunao|suna\s*do|dikhao|dikha\s*do|vancho|batao|batavo)"):
        return "read my last note"
    if m(rf"(?:mera\s+|meri\s+|maru\s+)?(?:last|aakhri|akhri|chhell[ou])\s+note\s+(?:ko\s+|ne\s+)?(?:delete\s+{DO}|hata\s*(?:o|do)|mita\s*(?:o|do)|kadhi\s+nakho)"):
        return "delete my last note"
    if m(r"(?:mera\s+|meri\s+|maru\s+)?(?:last|aakhri|akhri|chhell[ou])\s+download\s+(?:kahan|kaha|kya)\s+(?:hai|he|chhe|che|gaya)"):
        return "where is my last download"
    if x := m(rf"(?:(?:mera|meri|maru|mari)\s+)?(?P<x>wi-?\s?fi|bluetooth)(?:\s+(?:ko|ne))?\s+(?:(?P<on>{START})|(?:band|bandh|off)\s+{DO})"):
        return f"turn {'on' if x['on'] else 'off'} {'bluetooth' if x['x'].lower() == 'bluetooth' else 'wifi'}"
    the = r"(?:is|iss|ye|yeh|aa)\s+(?P<k>file|folder)"  # what is open or selected in the folder window in front ("is folder mein kya hai", 2026-12-29)
    folders = r"(?:(?:(?:mera|meri|mere|maru|mari)\s+)?(?P<f>downloads?|desktop|documents|pictures|videos|music)(?:\s+folder)?|(?:is|iss|ye|yeh|aa)\s+folder)"
    if x := m(rf"{folders}\s+{IN}\s+(?:(?P<n>kitni|kitne|ketli|ketla)\s+(?:files?|cheez\w*)|(?:kya(?:\s+kya)?|shu|su|kaun\s*si\s+files?|kon\s*si\s+files?))\s*(?:hai|hain|he|chhe|che)?"):
        where = f"my {x['f'].lower().removesuffix('s') + 's' if x['f'].lower().startswith('download') else x['f'].lower()}" if x["f"] else "this folder"
        return f"how many files are in {where}" if x["n"] else f"what's in {where}"
    # how a folder shows its files, and the one that stands out (2026-12-29): "is folder ko date se sort karo", "downloads ki sabse badi file kholo"
    at = lambda x, inside="in ": f"{inside}my {x['f'].lower().removesuffix('s') + 's' if x['f'].lower().startswith('download') else x['f'].lower()}" if x["f"] else f"{inside}this folder"  # noqa: E731
    if x := m(rf"(?:{folders}\s+(?:ki\s+files?\s+)?(?:ko\s+|ne\s+)?)?(?P<by>name|naam|size|date|tarikh|type)\s+(?:se|ke\s+hisa+b\s+se|wise|pramane|thi)\s+(?:sort|arrange|jama|laga|goth\w*|lagao)\s*(?:{DO}|do|o)?"):
        return f"sort {at(x, '') if x['f'] else 'this folder'} by {({'naam': 'name', 'tarikh': 'date'}).get(x['by'].lower(), x['by'].lower())}"
    if x := m(rf"(?P<w>bade|bada|mota|chhote|chote|nana)\s+icons?\s+(?:dikhao|dikha\s*do|{DO}|batao|batavo)"):
        return f"show {'large' if x['w'].lower()[0] in 'bm' else 'small'} icons"
    if x := m(rf"(?:{folders}\s+(?:ke|ki|ka|na|{IN})\s+)?(?:(?:saare|sare|sab|badha)\s+)?(?:khali|empty)\s+folders?\s+(?:ko\s+)?(?:delete\s+{DO}|hata\s*(?:o|do)|kadhi\s+nakho)"):
        return f"delete all empty folders {at(x)}"
    if x := m(rf"{folders}\s+(?:ke|ki|ka|na|ni|{IN}(?:\s+se)?)\s+(?:sabse|sauthi)\s+(?P<w>bad[aiu]|mot[aiu]|chhot[aiu]|chot[aiu]|nan[aiu]|puran[aiu]|jun[aiu])\s+(?P<k>file|photo|video|pdf|song)\s+(?:(?P<o>khol(?:o|\s*do)|dikhao)|(?P<d>delete\s+{DO}|hata\s*(?:o|do))|(?:kaun\s*si|kon\s*si|kai|kya)\s+(?:hai|he|chhe|che))"):
        w = "oldest" if x["w"].lower()[:3] in ("pur", "jun") else "smallest" if x["w"].lower()[0] in "cn" else "biggest"
        return f"{'open' if x['o'] else 'delete' if x['d'] else 'what is'} the {w} {x['k'].lower()} {at(x)}"
    if x := m(rf"{folders}\s+(?:ke|ki|na|{IN})\s+(?:saare|sare|saari|sari|sab|badha|badhi)\s+(?P<k>photo|video|pdf|file)s?\s+(?:ko\s+)?select\s+{DO}"):
        return f"select all the {x['k'].lower()}s {at(x)}"
    if m(rf"(?:ek\s+)?folder\s+(?:upar|uper|peeche|pichhe)\s+(?:jao|jaao|chalo|ja)"):
        return "go up one folder"
    if x := m(rf"(?:is|iss|aa)\s+(?P<k>document|file|pdf)\s+{IN}\s+(?:kitne|ketla)\s+(?:words?|shabd|shabdo)\s*(?:hai|hain|he|chhe|che)?"):
        return f"how many words are in this {x['k'].lower()}"
    if x := m(rf"(?:is|iss|aa)\s+(?P<k>file|folder|photo|pdf)\s+(?:ka|nu)\s+(?:desktop\s+(?:pe|par|per)\s+)?shortcut\s+(?:desktop\s+(?:pe|par|per)\s+)?(?:{DO}|bana\s*(?:o|do)|banavo)"):
        return f"make a shortcut of this {x['k'].lower()} on my desktop"
    if m(rf"(?:yahan|yaha|yahaan|idhar|ahi|ahiya)\s+(?:pe\s+|par\s+)?(?:ek\s+)?(?:naya|navu|new)\s+folder\s+(?:{DO}|bana\s*(?:o|do)|banavo)"):
        return "make a new folder here"
    if m(r"(?:maine|mene|me)\s+(?:last|aakhri|akhri|abhi|chhelle)\s+(?:mein\s+)?(?:kya|kaun\s*si\s+file|shu)\s+delete\s+(?:kiya|kari|ki|karyu)(?:\s+(?:tha|thi|hai))?"):
        return "what did i delete last"
    # the file selected there: who made it, from where, what opens it; two compared; Explorer's switches; a terminal here (2026-12-29)
    doc = r"(?:is|iss|ye|yeh|aa)\s+(?P<k>file|document|pdf|photo)"
    if x := m(rf"{doc}\s+(?:ko\s+)?(?:(?P<who>kisne|kone)\s+(?:banay[aio]|banavi|banavyu|likh[aio]|likhi|khichi|li)|(?P<app>(?:kis|kya)\s+(?:app|program|software)\s+(?:se|mein|me)|kai\s+app\s+thi)\s+(?:banay[aio]|bani|banavi)|(?P<at>kahan|kaha|kya)\s+(?:se|thi)\s+(?:download\s+(?:ki|kiya|hui|kari|kare?li|thai)|aay[aio]|aa?i|mili))(?:\s+(?:thi|tha|hai|he|chhe|che|gayi|gai))*"):
        return f"where did this {x['k'].lower()} come from" if x["at"] else f"{'who' if x['who'] else 'which program'} made this {x['k'].lower()}"
    if x := m(rf"{doc}\s+(?:maine\s+|mene\s+|me\s+)?(?:last|aakhri\s+baar|akhri\s+baar|chhelle)\s+(?:maine\s+)?(?:kab|kyare)\s+(?:kholi|khola|khuli|kholyu)(?:\s+(?:thi|tha|hai))?"):
        return f"when did i last open this {x['k'].lower()}"
    if x := m(rf"(?:kya\s+)?{doc}\s+(?:safe|surakshit)\s+(?:hai|he|chhe|che)(?:\s+kya)?|(?:kya\s+)?{doc.replace('?P<k>', '?P<k2>')}\s+(?:{IN}\s+)?virus\s+(?:hai|he|chhe|che)(?:\s+kya)?"):
        return f"is this {(x['k'] or x['k2']).lower()} safe"
    if x := m(rf"(?:is|iss|aa)\s+(?P<k>file|document|pdf|photo)\s+(?:ka|nu)\s+(?:naam|name)\s+copy\s+{DO}"):
        return f"copy the name of this {x['k'].lower()}"
    if m(rf"(?:kya\s+)?(?:in|inn|ye|yeh|aa)\s+(?:do|dono|be|banne)\s+files?\s+(?:(?:ko\s+|ne\s+)?compare\s+{DO}|(?:same|ek\s+jaisi|ek\s+hi|sarkhi)\s+(?:hain?|he|chhe|che)(?:\s+kya)?|(?:mein|me|ma)\s+(?:kya|shu)\s+(?:farak|fark|difference|antar)\s+(?:hai|he|chhe|che))"):
        return "compare these two files"
    if x := m(rf"(?P<h>hidden\s+files?|chhupi\s+hui\s+files?)\s+(?:ko\s+)?(?:(?P<no>chhupa\s*(?:o|do)|chupa\s*(?:o|do)|hide\s+{DO}|mat\s+dikhao)|dikha\s*(?:o|do)|show\s+{DO}|batavo)|(?:file\s+)?extensions?\s+(?:ko\s+)?(?:(?P<no2>chhupa\s*(?:o|do)|chupa\s*(?:o|do)|hide\s+{DO}|mat\s+dikhao)|dikha\s*(?:o|do)|show\s+{DO}|batavo)"):
        return f"{'hide' if x['no'] or x['no2'] else 'show'} {'hidden files' if x['h'] else 'file extensions'}"
    if x := m(rf"(?:(?:yahan|yaha|yahaan|idhar|ahi|ahiya)(?:\s+(?:pe|par))?|{folders}\s+{IN})\s+(?P<x>terminal|cmd|power\s?shell|command\s+prompt)\s+(?:khol(?:o|\s*do)|kholo|open\s+{DO}|chalu\s+{DO})"):
        return f"open {x['x'].lower()} {at(x) if x['f'] else 'here'}"
    # a copy beside it, their names as a list, how much they take together, the Wi-Fi password's page (2026-12-29)
    if x := m(rf"(?:is|iss|aa)\s+(?P<k>folder|file|photo|video|pdf|document)\s+(?:ka|ki|ko|nu|no)\s+(?:ek\s+)?(?:(?P<b>back\s?-?up)|copy|duplicate)\s+(?:{DO}|bana\s*(?:o|do)|banavo|banavi\s+do|le\s*(?:lo|o))"):
        return f"make a {'backup' if x['b'] else 'copy'} of this {x['k'].lower()}"
    if x := m(rf"(?:(?:in|inn|aa)\s+(?:sab\s+|saari\s+|sari\s+|badhi\s+)?(?P<sel>files?|photos?|videos?)|{folders}\s+(?:ki|ke|ni|na|{IN}\s+se)\s+(?:(?:sab|saari|sari|saare|badhi)\s+)?(?P<k>files?|photos?|videos?))\s+(?:ke|ka|na|nu)\s+(?:naam|name|names)\s+copy\s+{DO}"):
        return f"copy the names of these {x['sel'].lower().removesuffix('s')}s" if x["sel"] else f"copy the names of the {x['k'].lower().removesuffix('s')}s {at(x)}"
    if x := m(rf"(?:in|inn|aa)\s+(?:sab\s+|saari\s+|sari\s+|badhi\s+)?(?P<k>files?|photos?|videos?)\s+(?:ka|ki|nu|ni)\s+(?:total\s+|kul\s+)?size\s+(?:kitn[ai]|ketl[iu]|kya)\s*(?:hai|he|chhe|che)?"):
        return f"what's the total size of these {x['k'].lower().removesuffix('s')}s"
    if m(rf"aaje?\s+(?:maine\s+|mene\s+|me\s+)?(?:jo\s+(?:kuch\s+|bhi\s+)*|je\s+(?:kai\s+)?)download\s+ki(?:ya|ye|dhu|dha)(?:\s+(?:hai|tha|chhe|che))?\s+(?:wo\s+|te\s+)?(?:sab\s+|badhu\s+)?(?:(?:delete|remove)\s+{DO}|hata\s*(?:o|do)|delete\s+kari\s+do)"):
        return "delete everything i downloaded today"
    gone = (r"(?P<w>aaje?|kal|gai\s?kal|gaye?\s+kal|pars[ou]n?|(?P<which>is|iss|aa|pichh?l[aei]|last|gay[aei]|gai)\s+(?P<span>hafta|hafte|week|athvadiy[ae]|mahin[aeo]|month|saal|varsh|year)|"
            r"(?:(?:is|last|pichh?l[aei])\s+)?(?:diwali|holi|navratri|christmas|january|february|march|april|may|june|july|august|september|october|november|december|(?:mon|tues|wednes|thurs|fri|satur|sun)day))")
    x = m(rf"{gone}(?:\s+(?:ki|ke|ka|na|ni|nu|wal[aei])|_na)\s+(?:saari\s+|sari\s+|sab\s+|badh[aiu]\s+)?(?P<k>photo|picture|video|screenshot|recording|pdf)s?\s+(?:{SHOW}|(?:ko\s+|ne\s+)?(?P<d>(?:delete|remove)\s+{DO}|hata\s*(?:o|do)|delete\s+kari\s+do))")
    n = None if x else m(rf"{gone}\s+(?:(?:maine|mene|me|mein)\s+)?(?:kitn[aei]|ketl[aiu])\s+(?P<k>photo|picture|video|screenshot|recording)s?\s+(?:l[iy]e?|liy[ae]|khee?nch[ei]n?|banay[ei]|padya|lidha)(?:\s+(?:the|thi|hai|hain))?")
    if x := x or n:
        w = " ".join(x["w"].lower().split())
        if x["span"]:
            w = f"{'this' if x['which'].lower() in ('is', 'iss', 'aa') else 'last'} {'week' if re.match('haf|week|ath', x['span'], re.I) else 'month' if re.match('m', x['span'], re.I) else 'year'}"
        else:  # ("kal" is tomorrow too: a photo is from yesterday)
            w = "today" if w.startswith("aaj") else "yesterday" if w.endswith("kal") else "the day before yesterday" if w.startswith("pars") else re.sub(r"^(?:is|pichh?l[aei])\s+", "last ", w)
        return f"how many {x['k'].lower()}s did i take {w}" if n else f"{'delete' if x['d'] else 'show me'} my {x['k'].lower()}s from {w}"
    few = r"(?:meri\s+|mere\s+|mari\s+|mara\s+)?(?:last|aakhri|akhri|pichhl[ie]|pichl[ie]|chhell[aiu])\s+(?P<n>[2-9]|1\d|do|teen|char|paanch|das|be|tran|panch)\s+(?P<k>photo|picture|screenshot|video|download|pdf)s?"
    if x := m(rf"{few}\s+(?:ko\s+|ne\s+)?(?:(?P<s>dikha\s*(?:o|do)|dekhao|bata\s*(?:o|vo)|batavo)|(?P<o>kholo|khol\s+(?:do|o))|(?P<d>(?:delete|remove)\s+{DO}|hata\s*(?:o|do)|delete\s+kari\s+do)|(?P<p>(?:mere\s+|mara\s+)?phone\s+(?:pe|par|pr|ma)\s+(?:bhej\s*(?:o|do)|moklo)))"):
        n = {"do": 2, "be": 2, "teen": 3, "tran": 3, "char": 4, "paanch": 5, "panch": 5, "das": 10}.get(x["n"].lower(), x["n"])
        its = f"my last {n} {x['k'].lower()}s"
        return f"show me {its}" if x["s"] else f"open {its}" if x["o"] else f"delete {its}" if x["d"] else f"send {its} to my phone"
    if x := m(rf"(?:(?:meri\s+|mari\s+)?(?P<b>browser|browsing|chrome|brave|edge)\s+(?:ki\s+|ni\s+)?(?P<k>history|cache|cookies)|(?:meri\s+|mari\s+)?(?P<c>cookies))\s+(?:clear|delete|saaf|saf)\s+(?:{DO}|kari\s+do)"):
        return "delete my cookies" if x["c"] else f"clear my browsing {x['k'].lower()}" if x["b"].lower() in ("browser", "browsing") and x["k"].lower() == "history" else f"clear the {x['k'].lower()} in {x['b'].lower() if x['b'].lower() != 'browsing' else 'browser'}"
    if m(rf"(?:ye|yeh|is|iss|aa)\s+(?:web\s*)?page\s+(?:ko\s+|ne\s+)?(?:pdf\s+(?:mein|me|ma|banake|bana\s*ke)\s+save\s+{DO}|(?:ka|ki|ko|nu|ni)\s+pdf\s+(?:bana\s*(?:o|do)|banavo))"):
        return "save this page as a pdf"
    if x := m(r"(?:meri|mere|mari|mara)\s+(?P<k>photo|video|screenshot|gaan[ea])s?\s+(?:kitn[aie]|ketl[aiu])\s+(?:jagah|jagya|space|storage)\s+(?:le|lete|leti|roke|rok)(?:\s+(?:rah[iea]|rahi|chhe|che))?(?:\s+(?:hai|hain|chhe|che))?"):
        return f"how much space do my {'songs' if x['k'].lower().startswith('gaan') else x['k'].lower() + 's'} take"
    if x := m(rf"(?:ye|yeh|is|iss|aa|(?P<it>isko|ise|aane|ene))(?:\s+(?P<k>file|pdf|photo|document|page))?\s+(?:ko\s+|ne\s+|(?:ki|ke|ni)\s+(?P<n>\d{{1,2}}|do|teen|be|tran)\s+cop(?:y|ies)\s+)?print\s+(?:{DO}|nikaa?lo|nikaa?l\s+do|kaa?dho)"):
        n = x["n"] and {"do": "2", "be": "2", "teen": "3", "tran": "3"}.get(x["n"].lower(), x["n"])
        return f"print {f'{n} copies of ' if n and n != '1' else ''}this{' ' + x['k'].lower() if x['k'] else ''}"
    if x := m(rf"(?:last|aakhri|akhri|chhell[aiou])\s+(?:download\s+(?:ki\s+hui|kari|kareli?)\s+|downloaded\s+)(?P<k>file|pdf|photo|document)\s+print\s+(?:{DO}|nikaa?lo)"):
        return f"print the last {x['k'].lower()} i downloaded"
    if x := m(rf"{folders}\s+(?:se|{IN}\s+se|ki|ke|na|ni)\s+(?:saari\s+|sari\s+|sab\s+|badhi\s+)?(?:duplicate|double)\s+(?P<k>files?|photos?|videos?)\s+(?:delete|hata|nikal|kadhi|kaadhi)\s*(?:kar\s*)?(?:do|de|o|nakho|naakho)?"):
        return f"delete the duplicate {x['k'].lower().removesuffix('s')}s {at(x)}"
    if m(r"(?:is|iss|aa)\s+zip\s+(?:file\s+)?(?:mein|me|ma|maa|ke\s+andar)\s+(?:kya(?:\s+kya)?|shu)\s+(?:hai|he|chhe|che)"):
        return "what's inside this zip"
    if m(r"(?:is|iss|aa)\s+excel\s+(?:file\s+)?(?:mein|me|ma|maa)\s+(?:kitn[aei]|ketl[aiu])\s+rows?\s+(?:hai|hain|he|chhe|che)"):
        return "how many rows are in this excel file"
    if x := m(rf"(?:in|inn|aa)\s+(?P<k>text|csv)\s+files?\s+(?:ko|ne)\s+(?:ek\s+)?(?:combine|merge|jod|bhega)\s*{DO}?"):
        return f"combine these {x['k'].lower()} files"
    if x := m(rf"(?:(?P<one>is|iss)|in|inn|aa)\s+(?P<k>files?|photos?|videos?)\s+(?:ke|ka|na|nu)\s+(?:naam|name)\s+(?:mein|me|ma|maa)\s+(?P<x>\S(?:.{{0,40}}\S)?)\s+(?:add\s+{DO}|jod\s*(?:do|o)|daal\s*(?:do|o)|likh\s*(?:do|o)|umero)"):
        t = "today's date" if re.fullmatch(r"(?:aaj|aaje?)\s*(?:ki|ni)?\s+(?:date|tarikh|taarikh)", x["x"], re.I) else x["x"]
        return f"add {t} to the name of this {x['k'].lower().removesuffix('s')}" if x["one"] else f"add {t} to the names of these {x['k'].lower().removesuffix('s')}s"
    if x := m(r"(?P<n>do|teen|be|tran)\s+folder\s+(?:upar|uper|peeche|pichhe)\s+(?:jao|jaao|chalo|ja)"):
        return f"go up {'two' if x['n'].lower() in ('do', 'be') else 'three'} folders"
    if m(r"(?:mer[aei]\s+|mar[au]\s+|ghar\s+(?:ke|ka|na)\s+)?wi-?\s?fi\s+(?:ka|ki|no|nu)\s+password\s+(?:kya\s+(?:hai|he)|shu\s+(?:chhe|che)|batao|bata\s*do|dikhao|dikha\s*do|batavo)"):
        return "what's the wifi password"
    if m(r"(?:mera\s+|maru\s+)?(?:net|internet|data|wi-?\s?fi)\s+(?:kaun(?:\s*si|\s*sa)?|kon(?:\s*si|\s*sa)?|kai)\s+(?:app|program)\s+(?:use\s+)?(?:kha|kar|khay|vapre)\s*(?:rah[aei]|chhe|che)?(?:\s+(?:hai|he))?"):
        return "which app is using the internet"
    # pictures and PDFs selected there (files.remake, 2026-12-29): "is photo ko chhota karo", "in pdfs ko merge karo"
    pics = r"(?:(?P<one>is|iss|ye|yeh|aa)|(?P<all>in|inn|ye|yeh|aa)(?:\s+(?:saari|saare|sab|badhi|badha))?)\s+(?P<k>(?:photo|picture|image|pic|screenshot|pdf|file|video|song|clip|recording)(?P<s>s)?)\s+(?:ko\s+|ne\s+)?"
    this = lambda x: ("these " + x["k"].lower().removesuffix("s") + "s") if x["s"] or x["all"] else f"this {x['k'].lower()}"  # noqa: E731
    if x := m(rf"{pics}(?:ka\s+size\s+(?:kam|chhot[aio]|chot[aio]|ghata)\s*{DO}|(?:chhot[aiou]|chot[aiou]|nan[aiou]|compress)\s+{DO})"):
        return f"make {this(x)} smaller"
    if x := m(rf"{pics}(?P<to>jpe?g|png|webp|pdf|word|excel|text|mp3|mp4|gif|audio)\s+(?:file\s+)?(?:{IN}\s+)?(?:(?:convert|change)\s+{DO}|badal\s*(?:o|do)|bana\s*(?:o|do)|banavo|banavi\s+do)"):
        return f"convert {this(x)} to {x['to'].lower()}"
    if x := m(rf"{pics.replace('|video|song|clip|recording', '')}(?:mein\s+se|me\s+se|ka|ke|se|nu|no|mathi)\s+(?:saara\s+|sara\s+|pura\s+|badhu\s+)?(?:text|likha\s+hua|words)\s+(?:(?P<c>copy)\s+{DO}|nikal\s*(?:o|do)|kadho|kadhi\s+do|extract\s+{DO})"):
        return f"{'copy' if x['c'] else 'extract'} the text from {this(x)}"
    if x := m(rf"{pics.replace('photo|picture|image|pic|screenshot|pdf|file|video|song|clip|recording', 'pdf|file')}(?:ke\s+(?:saare\s+|sab\s+)?pages?\s+(?:alag|juda)(?:\s+alag|\s+juda)?\s+{DO}|(?:split|alag|juda)\s+{DO})"):
        return f"split {this(x)}"
    # a photo cropped, brightened, flipped (2026-12-29): "is photo ko square mein crop karo", "is photo ko thoda bright karo"
    pic = pics.replace("|pdf|file|video|song|clip|recording", "")
    if x := m(rf"{pic}(?:(?P<sh>square|gol|round|passport\s+size)\s+(?:{IN}\s+)?)?(?:crop|kaat|cut)\s*(?:{DO}|do|o)|{pic.replace('?P<', '?P<b_')}(?P<b_sh>square|gol|passport\s+size)\s+(?:ka\s+|ki\s+)?(?:{DO}|bana\s*(?:o|do))"):
        b, sh = "" if x["k"] else "b_", x["sh"] or x["b_sh"]
        return f"crop {'these' if x[b + 's'] or x[b + 'all'] else 'this'} {x[b + 'k'].lower()}" + (f" to {'a circle' if sh.lower() in ('gol', 'round') else 'passport size' if sh.lower().startswith('pass') else 'a square'}" if sh else "")
    if x := m(rf"{pic}(?:(?P<w>thod[aiu]|bahut|zyada|jyada|aur)\s+)?(?P<l>bright|dark|sharp|roshan)\s+(?:{DO}|bana\s*(?:o|do))"):
        return f"make {this(x)} {dict(t='a little ', b='a lot ').get((x['w'] or ' ')[0].lower(), '')}{'brighter' if x['l'].lower() in ('bright', 'roshan') else x['l'].lower() + 'er'}"
    if x := m(rf"{pic}(?:(?P<w>thod[aiu]|bahut|zyada|jyada)\s+)?(?:blur|dhundhl[ai]|dhundl[ai]|jhankh[aiu])\s+(?:{DO}|bana\s*(?:o|do))"):
        return f"blur {this(x)}" + {"t": " a little", "b": " a lot", "z": " a lot", "j": " a lot"}.get((x["w"] or " ")[0].lower(), "")
    if x := m(pic.replace(r"(?:ko\s+|ne\s+)?", r"(?:(?:pe|par|per|upar|uper)\s+|ke\s+up[ae]r\s+)") + rf"(?P<n>\S+(?:\s+\S+){{0,7}}?)\s+(?:likh(?:o|\s*do|\s*dena)|lakho|lakhi\s+do)"):
        return f"write {own(x, 'n')} on {this(x)}"
    if x := m(rf"{pic}(?:ek\s+saath\s+|saath\s+mein\s+|side\s+by\s+side\s+|baju\s+baju\s+)(?:rakh(?:o|\s*do)|laga\s*(?:o|do)|jod\s*(?:o|do)|{DO})"):
        return f"put {this(x)} side by side"
    if x := m(rf"(?:is|iss|aa|(?P<all>in|inn))\s+pdfs?\s+(?:{IN}|ke|na|par|pe)\s+pages?\s+(?:number|no)s?\s+(?:daal|dal|laga|nakh|add)\s*(?:{DO}|do|o)?"):
        return f"add page numbers to {'these pdfs' if x['all'] else 'this pdf'}"
    if x := m(rf"{pics.replace('|pdf|file|', '|').replace('|song', '')}(?:flip|mirror)\s+{DO}"):
        return f"flip {this(x)}"
    if x := m(rf"{pic}(?:ka|ki|ko|se|nu|no|mathi)?\s*(?:ek\s+)?(?P<w>collage|video|slide\s?show)\s+(?:mein\s+)?(?:{DO}|bana\s*(?:o|do)|banavo|banavi\s+do)"):  # ("in photos ka collage bana do")
        return f"make a {'collage of' if x['w'].lower() == 'collage' else 'slideshow from'} {this(x)}" if x["s"] or x["all"] else None
    # videos and songs (2026-12-29): "is video se audio nikal do", "is video ki awaaz hata do", "is video ko 0:10 se 0:40 tak kaat do"
    if x := m(rf"{pics}(?:(?:se|mein\s+se|me\s+se|ka|ki|mathi)\s+)(?:sirf\s+)?(?:(?P<out>(?:audio|awaa?z|sound|gaana|mp3)\s+(?:nikal\s*(?:o|do)|kadho|kadhi\s+do|extract\s+{DO}))|(?:audio|awaa?z|sound)\s+(?:hata\s*(?:o|do)|band\s+{DO}|remove\s+{DO}))"):
        return f"extract the audio from {this(x)}" if x["out"] else f"remove the sound from {this(x)}"
    if x := m(rf"{pics}(?P<a>\d{{1,2}}:\d{{2}})\s+(?:se|thi)\s+(?P<b>\d{{1,2}}:\d{{2}})\s+(?:tak\s+|sudhi\s+)?(?:kaat|kat|cut|trim|rakh)\s*(?:{DO}|do|o|lo)?"):
        return f"trim {this(x)} from {x['a']} to {x['b']}"
    if x := m(rf"{pics}(?:(?:ek\s+(?:pdf|saath)\s*(?:{IN}\s+)?)?(?:merge|join|combine)\s+{DO}|(?:ek\s+pdf\s+(?:{IN}\s+)?)?jod\s*(?:o|do)|ek\s+pdf\s+(?:bana\s*(?:o|do)|banavo))"):
        return f"merge these {x['k'].lower().removesuffix('s')}s"
    if x := m(rf"{pics}(?:(?P<w>left|right|ulta|seedh[aiu])\s+)?(?:ghuma\s*(?:o|do)|rotate\s+{DO}|fervo|feravo)"):
        return f"rotate {this(x)}" + ({"left": " to the left", "right": " to the right", "ulta": " 180 degrees"}.get((x["w"] or "").lower(), ""))
    # several at once, a new folder for them, and a photo as the wallpaper (2026-12-29)
    if x := m(rf"{pics}(?:mer[aei]\s+|mar[au]\s+)?(?:desktop\s+(?:ka|nu)\s+)?wallpaper\s+(?:bana\s*(?:o|do)|banavo|banavi\s+do|set\s+{DO}|laga\s*(?:o|do)|rakh(?:o|\s*do))"):
        return f"set {this(x)} as my wallpaper" if not x["s"] and not x["all"] else None
    if x := m(rf"{pics}(?:(?:ek\s+)?(?:naye|naya|nava|navu)\s+)?folder\s+(?P<n>[\w-]+(?:\s+[\w-]+){{0,3}}?)\s+{IN}\s+(?:daal|dal|rakh|nakh|move)\w*(?:\s+(?:do|dena|karo|kar\s+do))?"):
        return f"move {this(x)} into a new folder called {own(x, 'n')}"
    every = r"(?:sab|sabhi|saari|saare|sari|badhi|badha)\s+(?P<k>photo|picture|image|screenshot|pdf|video|zip|file)s?(?:\s+files?)?"
    if x := m(rf"(?:mer[aei]\s+|mar[ai]\s+)?(?P<f>downloads?|desktop|documents|pictures|videos)\s+(?:folder\s+)?(?:ki|ke|ka|se|ni|na|mein|me|ma|mathi)\s+{every}\s+(?:ko\s+|ne\s+)?(?:(?:delete\s+{DO}|hata\s*(?:o|do)|mita\s*(?:o|do))|(?P<to>downloads?|desktop|documents|pictures|videos)\s+{IN}\s+(?P<c>copy\s+)?(?:daal|dal|rakh|nakh|move|kar)\w*(?:\s+(?:do|dena|karo|kar\s+do))?)"):
        k, where = {"zip": "zip file"}.get(x["k"].lower(), x["k"].lower()) + "s", x["f"].lower().replace("download", "downloads").replace("ss", "s")
        return f"{'copy' if x['c'] else 'move'} all the {k} in my {where} to {x['to'].lower()}" if x["to"] else f"delete all the {k} in my {where}"
    if x := m(rf"{folders}\s+{IN}\s+(?:kitni|kitne|ketli|ketla)\s+(?P<k>photos?|pictures?|images?|pdfs?|videos?|songs?)\s*(?:hai|hain|he|chhe|che)?"):
        where = f"my {x['f'].lower().removesuffix('s') + 's' if x['f'].lower().startswith('download') else x['f'].lower()}" if x["f"] else "this folder"
        return f"how many {x['k'].lower().removesuffix('s')}s are in {where}"
    one = the.replace("file|folder", "file|folder|photo|picture|image|pdf|document|screenshot|recording|video|song")  # (the one selected there, by what it is)
    if x := m(rf"{one}\s+(?:ko\s+|ne\s+)?(?:mer[aei]\s+|mar[aiu]\s+)?(?P<f>downloads?|desktop|documents|pictures|videos|music)\s+(?:folder\s+)?(?:{IN}\s+)?(?:(?P<c>copy)\s+{DO}|(?:daal|dal|rakh|nakh|move|shift)\w*(?:\s+(?:do|dena|de|karo|kar\s+do))?)"):
        return f"{'copy' if x['c'] else 'move'} this {x['k'].lower()} to {x['f'].lower().replace('download', 'downloads').replace('ss', 's')}" if x["k"].lower() != "folder" else None
    if x := m(rf"{one}\s+(?:ko\s+|ne\s+)?(?:delete\s+{DO}|mita\s*(?:o|do))"):  # (not "hata do": it can mean closing it)
        return f"delete this {x['k'].lower()}"
    if x := m(rf"{the}\s+(?:ko\s+|ne\s+)?{OPEN}"):
        return f"open this {x['k'].lower()}"
    if m(rf"(?:is|iss|ye|yeh|aa)\s+file\s+(?:{IN}\s+(?:kya|shu|su)(?:\s+(?:likha|likhelu|lakhelu))?\s*(?:hai|he|chhe|che)|ka\s+matlab\s+(?:kya\s+(?:hai|he)|batao|samjhao))"):
        return "what's in this file"
    if x := m(r"(?:is|iss|ye|yeh|aa)\s+file\s+(?:ko\s+|ne\s+|ka\s+|ki\s+|nu\s+)?(?:(?P<r>padh(?:o|\s*do|\s*ke\s+(?:sunao|batao)|kar\s+(?:sunao|batao))|vancho|vanchi\s+(?:sambhlavo|do))|(?:(?:short\s+)?(?:summary|saar)\s+(?:do|batao|bana\s*(?:o|do)|aapo|likho)|summari[sz]e\s+(?:karo|kar\s*do)))"):
        return "read this file" if x["r"] else "summarize this file"
    if m(rf"(?:is|iss|ye|yeh|aa)\s+(?:web\s*)?(?:page|link|website|article|video)\s+(?:ko\s+|ne\s+)?(?:(?:mere|mara|meri)\s+)?notes?\s+{IN}\s+(?:(?:daal|dal|likh|rakh|jod|nakhi|lakhi)\s*(?:o|do|lo|dena)|(?:save|add|note)\s+{DO})"):
        return "add this page to my notes"
    if x := m(rf"{one}\s+(?:ka|nu)\s+na+m\s+(?P<to>[^\\/:*?<>|]{{1,60}}?)\s+(?:rakh(?:o|\s*do|\s+dena)|kar(?:o|\s*do)|rakhi\s+do)"):
        return f"rename this {x['k'].lower()} to {own(x, 'to')}"
    if x := m(rf"(?:{the}|(?:(?:mera|mere|maru)\s+)?(?P<f>downloads|desktop|documents|pictures|videos|music)\s+folder)\s+(?:ko\s+|ne\s+|ki\s+|ka\s+)?zip\s+(?:{DO}|bana\s*(?:o|do))"):
        return f"zip {'my ' + x['f'].lower() + ' folder' if x['f'] else 'this ' + x['k'].lower()}"
    if x := m(rf"{one}\s+(?:ko\s+|ne\s+)?(?:(?:mere|mara)\s+)?(?:phone|mobile)\s+(?:{IN}|ko)\s+(?:bhej(?:o|\s*do|\s+dena)|send\s+{DO}|mokl(?:o|i\s+do))"):
        return f"send this {x['k'].lower()} to my phone"
    if m(rf"(?:mera\s+|meri\s+|maru\s+)?(?:last|aakhri|akhri|chhell[ou])\s+download\s+(?:ko\s+)?(?:delete\s+{DO}|hatao|hata\s*do|mita\s*do)"):
        return "delete my last download"
    if x := m(rf"(?:(?:mere|meri|mera|mara|mari|saare|sare|sab|badha)\s+)*(?:purane|purani|purana|juna|juni)\s+(?P<w>screen\s*shots?|downloads?)\s+(?:ko\s+)?(?:delete\s+{DO}|hatao|hata\s*do|mita\s*do|kadhi\s+nakho)"):
        return f"delete my old {'downloads' if x['w'].lower().startswith('d') else 'screenshots'}"
    named = r"(?:mera\s+|meri\s+|mere\s+|maru\s+|mari\s+)?(?:(?P<l>last|aakhri|akhri|chhell[aio])\s+(?P<w>screen\s*shot|photo)|(?P<f>(?!(?:is|iss|us|uss|ye|yeh|wo|woh|aa|ek|koi|sab|sabhi|saare|sare|badha|this|that|all)\b)(?!.*\b(?:wali|wala|wale)\b)[\w&' -]{2,40}?\s+(?:pdf|document|presentation|spreadsheet)))"
    x = m(named + r"\s+(?:ka|nu)\s+na+m\s+(?P<to>[^\\/:*?<>|]{1,60}?)\s+(?:rakh(?:o|\s*do|\s+dena)|kar(?:o|\s*do)|rakhi\s+do)") or m(named + rf"\s+(?:ko\s+|ne\s+)?(?:delete\s+{DO}|hata\s*(?:o|do)|mita\s*(?:o|do)|kadhi\s+nakho)")
    if x:
        it = f"my last {x['w']}" if x["l"] else f"my {x['f']}"
        return f"rename {it} to {x['to']}" if x.groupdict().get("to") else f"delete {it}"
    if m(r"(?:mujhe\s+)?(?:kal|gai\s*kale)\s+(?:wali|vali|jo)\s+file\s+(?:(?:pe|par)\s+kaam\s+(?:kiya|kar\s+raha)\s+(?:tha\s+)?(?:wo|woh)?\s*)?(?:kholo|khol\s*do|open\s+karo)"):
        return "open the file I was working on yesterday"
    if x := m(r"(?:mera|meri|maru)\s+(?:agla|agli|next)\s+(?P<x>reminder|alarm|timer)\s+(?:kab|kya|kitne\s+baje|kyare)\s+(?:hai|he|ka\s+hai|chhe|che)"):
        return f"what's my next {x['x'].lower()}"
    if x := m(r"(?:is|iss|ye|yeh|aa|this)\s+(?:web\s*)?(?:page|website|site|article)\s+(?:ko\s+|ne\s+|nu\s+|ka\s+)?(?P<l>hindi|gujarati|english)\s+(?:mein|me|main|ma)\s+(?P<o>translate|batao|samjhao|samjao|padho|kaho)(?:\s+(?:karo|kar\s*do|do))?"):
        return f"{'translate' if x['o'].lower() == 'translate' else 'summarize'} this page {'to' if x['o'].lower() == 'translate' else 'in'} {x['l'].lower()}"
    if x := m(r"(?P<n>\d[\d,.]*)\s+(?P<a>dollars?|euros?|pounds?|rupees?|rupaye)\s+(?:(?:mein|me|ka|ke|matlab)\s+)?(?:kitne|kitna|ketla)\s+(?P<b>dollars?|euros?|pounds?|rupees?|rupaye|rupiye|rupiya)(?:\s+(?:hai|hain|he|hote\s+hai|hote\s+hain|hota\s+hai|hoga|honge|thay|chhe))?"):
        return f"convert {x['n']} {x['a'].lower()} to {'rupees' if x['b'].lower().startswith('rup') else x['b'].lower()}"
    if x := m(r"(?:aaj\s+(?:ka\s+)?)?(?P<a>dollar|euro|pound)\s+(?:ka|no|nu)\s+(?:aaj\s+ka\s+)?(?:rate|bhav|bhaav)\s+(?:kya|kitna|shu|su|ketlo)\s+(?:hai|he|chhe|che)"):
        return f"what's the {x['a'].lower()} rate today"
    if m(r"(?:(?:mera|mara|maru)\s+)?(?:internet|net)\s+(?:chal\s+raha\s+(?:hai|he)|chalu\s+(?:hai|he|chhe|che)|chale\s+(?:chhe|che))(?:\s+(?:kya|ke\s+nahi|ya\s+nahi))?"):
        return "is my internet working"
    if x := m(r"(?P<d>\d{1,2}\s+[a-z]+(?:\s+\d{4})?|christmas|new\s+year|independence\s+day|republic\s+day|diwali|holi|uttarayan)\s+(?:ko\s+|ka\s+|na\s+|ne\s+)?(?:kaun\s?sa|konsa|kayo|kyo)\s+(?:din|vaar|var|divas)\s+(?:hai|he|hoga|chhe|che|hase)"):
        return f"what day is {x['d'].lower()}"
    if x := m(r"(?P<d>christmas|new\s+year|independence\s+day|republic\s+day|diwali|holi|uttarayan)\s+(?:kab|kyare)\s+(?:hai|he|chhe|che|aa\s*(?:rahi|raha)\s+hai|aaye?gi|aaye?ga|aavshe|padti\s+hai)"):
        return f"when is {x['d'].lower()}"
    if x := m(r"(?P<d>\d{1,2}\s+[a-z]+(?:\s+\d{4})?|christmas|new\s+year|independence\s+day|republic\s+day|diwali|holi|uttarayan)\s+(?:mein|me|ko|ma|ke\s+liye|tak)\s+(?:kitne|ketla)\s+(?:din|divas)\s+(?:baaki|baki|bache|bacha)(?:\s+(?:hai|hain|he|chhe|che))?"):
        return f"how many days until {x['d'].lower()}"
    if (x := m(rf"{MY}(?:windows\s+(?:ki|ke|ni)\s+)?(?P<x>[a-z][a-z -]{{1,18}}?)\s+(?:(?:ki|ke|ka|ni|nu|na)\s+)?settings?\s+{SHOW}")) and places.win_page(f"{x['x']} settings"):
        return f"open {x['x'].lower()} settings"
    if m(rf"{MY}(?:(?:desktop|laptop|pc)\s+(?:ka|ki|nu)\s+)?(?:wallpaper|background)\s+(?:ko\s+|ne\s+)?{CHANGE}"):
        return "change my wallpaper"
    if m(rf"windows\s+(?:(?:ka|ke|nu)\s+)?updates?\s+(?:check\s+{DO}|dekho|dekh\s*lo|juo|jo\s*jo)|windows\s+(?:ko\s+|ne\s+)?update\s+{DO}"):
        return "check for windows updates"
    if x := m(rf"(?:(?P<a>agl[ia]|agad\s?ni|aagal\s?ni|next)|(?:pichh?l[ia]|pachh?al\s?ni|previous))\s+slide(?:\s+(?:pe|par)\s+(?:jao|jaao|chalo|le\s+jao))?(?:\s+(?:dikhao|lao|{DO}))?"):
        return "next slide" if x["a"] else "previous slide"
    if m(rf"{MY}(?:slide\s?show|presentation)\s+(?:{START}|{RUN})"):
        return "start the slideshow"
    if m(rf"{MY}{LAST}\s+(?:photo|picture|pic|selfie)\s+{SHOW}|jo\s+(?:photo|picture|selfie)\s+(?:maine|mene|me)\s+(?:abhi\s+)?(?:li|khichi|khinchi|kheenchi|click\s+ki)(?:\s+(?:hai|thi))?\s+(?:wo|woh|vo|use)\s+{SHOW}"):
        return "open the last photo I took"
    if m(rf"{MY}{LAST}\s+screen\s?shot\s+{SHOW}"):
        return "open my last screenshot"
    if x := m(rf"(?:mer[aei]|mar[aiou]|apn[aei])\s+(?:(?:sare|saari|badha)\s+)?(?P<x>photos?|screenshots)\s+{SHOW}"):
        return f"show me my {'screenshots' if x['x'].lower().startswith('s') else 'photos'}"
    if x := m(rf"(?P<d>kal|kale|parso|parmdivse|(?:(?:agle|agla|aavta|is|next)\s+)?(?:{'|'.join(_DAYS)}|shukravaar|shanivaar|ravivaar|somvaar|mangalvaar|budhvaar|guruvaar)|(?P<n>{_N})\s+(?:din|divas)\s+(?:ke\s+)?(?:baad|bad|pachh?i))\s+(?:ko\s+|ne\s+|ni\s+|ki\s+)?"
              r"(?:kya|kaun\s?si|konsi|kaisi|kai|kayi|shu)\s+(?:date|tarikh|tareekh|tarik)\s+(?:hai|he|hogi|hoga|padegi|chhe|che|hase|hashe)"):  # ("kal" with "thi" is yesterday: not here)
        d = x["d"].lower()
        if x["n"]:
            return f"what date is it in {int(x['n']) if x['n'].isdigit() else _NUM[x['n'].lower()]} days"
        if d in ("kal", "kale", "parso", "parmdivse"):
            return f"what's the date {'tomorrow' if d.startswith('kal') else 'the day after tomorrow'}"
        return f"what's the date next {_DAYS[d.split()[-1].replace('vaar', 'var')]}"
    at = rf"notepad\s*(?:_ma|{IN}|(?:ko\s+)?{OPEN}\s+(?:aur|ane|and|phir)(?:\s+(?:us\s?mein|us\s?me|is\s?mein|is\s?me|ema))?)\s+"
    kind, on = r"(?:ek\s+)?(?P<k>kavita|poem|kahani|varta|story|nibandh|essay)", r"(?:par|pe|upar|vishe|ke\s+baare\s+mein|ke\s+bare\s+me)"
    if x := m(rf"{at}(?P<x>\S.*?)\s+{on}\s+{kind}\s+(?P<w>{WRITE})") or m(rf"{at}{kind}\s+(?P<w>{WRITE})\s+(?P<x>\S.*?)\s+{on}"):  # (its topic in their words; the language is the one asked in)
        k, lang = x["k"].lower(), " in gujarati" if x["w"].lower().startswith("lakh") else " in hindi"
        return f"write a {({'kavita': 'poem', 'kahani': 'story', 'varta': 'story', 'nibandh': 'essay'}).get(k, k)}{lang if k in ('kavita', 'kahani', 'varta', 'nibandh') else ''} about {own(x, 'x')} in notepad"
    in_it = r"(?:_ma|\s(?:mein|me|main|ma))"  # what is in a file (router.about_file finds it by this English; the AI gets the owner's own words)
    if x := m(rf"{MY}(?:(?P<last>{LAST})\s+(?P<k>pdf|document|screen\s?shot)|(?P<n>(?!{LAST}\b)[a-z0-9][\w-]*(?:\s+[\w-]+){{0,3}}?)\s+(?P<f>pdf|document|ppt|presentation|spreadsheet))(?:"
              rf"(?P<sum>\s+(?:(?:ka|ki|ko|nu|no|ne)\s+)?(?:summary|summari[sz]e|saar|saransh)(?:\s+(?:{DO}|batao|bata\s*do|de\s*do|do|dikhao|aapo|likho|banao))?)|"
              rf"\s+(?:ko\s+|ne\s+|ka\s+)?(?P<to>hindi|english|gujarati|marathi){in_it}\s+(?:translate|anuvad)\s+{DO}|"
              rf"{in_it}\s+(?P<w>(?:.*\s)?(?:kya|kitn[aei]|kab|kaun|shu|su|ketl[aiou]|kyare|kon)\b.*))"):
        if not (x["n"] and (_NOT.search(x["n"]) or re.search(r"\b(?:ko|ne|se|is|us|ye|yeh|wo|woh|aa|ek|koi)\b", x["n"], re.I))):
            it = f"my {own(x, 'n')} {x['f'].lower()}" if x["n"] else "my last screenshot" if x["k"].lower().startswith("screen") else f"the last {x['k'].lower()} I downloaded"
            return f"summarize {it}" if x["sum"] else f"translate {it} to {x['to'].lower()}" if x["to"] else f"what does {it} say"
    send = rf"(?:bhej(?:o|na|iye|{AUX[3:-1]})?|mokl(?:o|jo)|mokli\s+(?:do|aapo)|send\s+{DO})"
    to = r"(?:(?:(?:mer[ea]|mar[ae]|apne)\s+)?(?:phone|mobile)\s*(?:_ma|\s(?:pe|par|per|pr|mein|me|main|ma|ko))\s+)"
    if m(rf"(?:is|iss|ye|yeh|aa)\s+(?:web\s*)?(?:page|website|site|link|video)\s+(?:ko\s+|ka\s+link\s+|ne\s+)?{to}{send}"):
        return "send this page to my phone"
    if m(rf"(?:(?:ise|isko|isse|ye|yeh|wo|aa|aane|ene)\s+)?{to}{send}"):  # "screenshot lo aur mere phone par bhejo"
        return "send it to my phone"
    me = re.search(r"\b(?:mujhe|muje|mane)\b", line[:a], re.I) or re.search(to, c + " ", re.I)  # (said to whom: _LEAD has "mujhe" already)
    if x := me and m(rf"{to}?{MY}(?:(?P<last>{LAST})\s+(?P<k>download|photo|picture|selfie|screen\s?shot|pdf|file|video)|(?P<n>(?!{LAST}\b)[a-z0-9][\w-]*(?:\s+[\w-]+){{0,3}}?)\s+(?P<f>pdf|file|document|ppt|presentation))\s+(?:ko\s+|ne\s+)?{to}?{send}"):
        if x["n"] and not _NOT.search(x["n"]) and not re.search(r"\b(?:ko|ne|se)\b", x["n"], re.I):  # ("Amit ko lease pdf": to somebody else)
            return f"send me my {own(x, 'n')} {x['f'].lower()}"
        if x["last"]:
            k = x["k"].lower().replace("screen shot", "screenshot")
            return "send me my last " + {"picture": "photo", "selfie": "photo", "pdf": "pdf I downloaded", "file": "download", "video": "video I downloaded"}.get(k, k)
    if m(rf"full\s?screen\s+(?:mein\s+|me\s+)?(?:{DO}|dikhao)"):
        return "go full screen"
    if m(rf"(?:(?:mera|meri|maru|mari)\s+)?clipboard\s+(?:ko\s+|ne\s+)?(?:khali|khaali|saaf|saf|empty|clear)\s+{DO}"):
        return "clear my clipboard"
    if m(r"(?:maine\s+|me\s+)?(?:is\s?se|iss?ke|us\s?se)\s+(?:pehle|pahle|pehla)\s+(?:maine\s+)?kya\s+copy\s+(?:kiya|kia|kara)(?:\s+(?:tha|hai))?"):
        return "what did I copy before this"
    if m(r"(?:abhi\s+)?(?:kitne\s+baje\s+(?:hai|hain|he)|kitna\s+baj[ae]?\s+(?:hai|raha\s+hai)|kitne\s+baj\s+(?:rahe\s+hain?|gaye)|(?:time|samay)\s+(?:kya|kitna)\s+(?:hua|ho\s+raha|ho\s+gaya)(?:\s+hai)?|"
         r"(?:time|samay)\s+(?:kya|kitna)\s+hai|kya\s+time\s+(?:hua|ho\s+raha|hai)(?:\s+hai)?|time\s+batao|samay\s+batao|ketla\s+vagya(?:\s+chhe|\s+che)?|time\s+shu\s+thayo)"):
        return "what time is it"
    # the day, the room on a drive, what eats the battery, copy and paste (2026-12-25: English knew them all)
    if m(r"(?:aaj|aaje|aj|aje)\s+(?:(?:ki|ni|nu|no)\s+)?(?:(?:kaun\s?si|konsi|kya|kai|kaai|shu)\s+)?(?:tareekh|tarikh|taarikh|date)(?:\s+(?:kaun\s?si|konsi|kya|kai|shu))?(?:\s+(?:hai|he|hain|chhe|che|batao|bolo))?"):
        return "what's the date today"
    if m(r"(?:aaj|aaje|aj|aje)\s+(?:(?:kaun\s?sa|konsa|kya|kayo|shu)\s+(?:din|var|vaar|divas)|(?:din|var|vaar|divas)\s+(?:kaun\s?sa|konsa|kya|kayo))(?:\s+(?:hai|he|chhe|che))?"):
        return "what day is it"
    if x := m(r"(?P<d>[c-z])\s+(?:drive|disk)\s+(?:(?:mein|me|main|ma|par|pe|ki|ka|ni)\s+)?(?:(?:kitn[aei]|ketl[aiou])\s+(?:jagah|jagya|space|khali)|(?:jagah|jagya|space)\s+(?:kitn[aei]|ketl[aiou]))(?:\s+(?:bachi|baaki|baki|khali|free))?(?:\s+(?:hai|he|chhe|che))?"):
        return f"how much space is left on my {x['d'].lower()} drive"
    if m(r"(?:kaun\s?s[aie]|konsa|konsi|kayi|kai|kya)\s+(?:app|application|cheez|program)\s+(?:(?:sabse\s+)?(?:zyada|jyada|zada|vadhu|vadhare|sauthi\s+vadhu)\s+)?battery\s+(?:kha|use|khay|vapre)\S*(?:\s+(?:rah[aie]|kar\s+rah[aie]|kare|kar[ei])){0,2}(?:\s+(?:hai|he|chhe|che))?"):
        return "which app is using the most battery"
    if x := m(rf"(?:(?:ye|yeh|isko|ise|aa|aane)\s+)?(?P<do>copy|paste)\s+{DO}"):
        return f"{x['do'].lower()} this" if x["do"].lower() == "copy" else "paste it"
    if m(r"(?:mer[ie]|mara)?\s*(?:sare\s+|badha\s+)?reminders?\s+(?:dikhao|dikha\s*do|batao|batavo)"):
        return "show my reminders"
    # sound and music
    if m(rf"(?:(?:mera|meri|maru|mari)\s+)?(?:recycle\s+bin|trash)\s+(?:ko\s+|ne\s+)?(?:khali|khaali|saaf|saf|empty|clear)\s+{DO}"):
        return "empty the recycle bin"
    if m(r"(?:(?:mera|meri|mere|maru|mari|maro)\s+)?(?:laptop|pc|computer|screen)\s+(?:ko\s+|ne\s+)?(?:sone\s+mat\s+(?:do|dena)|suva\s+na\s+(?:do|deta)|(?:on|chalu)\s+(?:rakho|rakhna|rakhjo))"):
        return "keep my laptop awake"
    if m(rf"(?:agl[aei]|next|aglu|aagal(?:\s?nu)?|biju|dusra)\s+(?:wala\s+)?(?:{MUSIC}|video|track)?\s*(?:{PLAY}|{RUN}|{DO})?|gaana\s+(?:badlo|badal{AUX})|gana\s+badlo"):
        return "next video" if "video" in c.lower() else "next song"
    if m(rf"(?:pichl[aei]|previous|pachhlu|pehle\s+wala)\s+(?:wala\s+)?(?:{MUSIC}|video|track)\s*(?:{PLAY}|{RUN}|{DO})?"):
        return "previous song"
    app = r"(?P<a>spotify|vlc|chrome|brave|edge|firefox|discord|teams|zoom|whatsapp|telegram)\s+(?:ki|ka|ko|no|nu|ni)\s+"
    if x := m(rf"{app}{VOL}\s+(?:(?P<n>\d{{1,3}})\s*(?:%|percent|taka)?(?:\s+{IN})?\s+(?:set\s+)?(?:{DO}|rakho|rakh\s+do|rakhjo)|(?P<u>{UP})|(?P<d>{DOWN})|(?P<o>band|bandh|mute)\s+{DO})"):
        return f"set the volume of {x['a']} to {x['n']}" if x["n"] else f"mute {x['a']}" if x["o"] else f"turn {x['a']} {'up' if x['u'] else 'down'}"
    if m(r"(?:ek\s+baar\s+)?(?:(?:ph?ir|fir)(?:\s+se)?|dobara|dubara|fari(?:\s*thi)?|pach[hu]+)\s+(?:bol(?:o|iye|na|jo)?|kaho|kahiye|bata(?:o|na)|kaho\s+ne)|(?:tumne|aapne|tame)?\s*(?:abhi\s+)?(?:kya|shu)\s+(?:bola|kaha|kahyu|bolya)"):
        return "say that again"
    units = r"(?:acres?|gunthas?|hectares?|gaj|vaar|kms?|kilomet(?:er|re)s?|miles?|met(?:er|re)s?|feet|foot|ft|inch(?:es)?|kgs?|kilos?|grams?|pounds?|quintals?|(?:sq\.?|square)\s*(?:ft|feet|foot|yards?|m|met(?:er|re)s?))"
    if x := m(rf"(?P<n>(?:\d[\d.,]*(?:\s*(?:lakh|crore))?|ek|one)\s*{units})\s+{IN}\s+(?:kitn[aei]|ketl[aiu])\s+(?P<b>{units})(?:\s+(?:hot[aei]|thay|hai|hain|he|che|chhe|ho))*"):
        return "how many " + x["b"] + " in " + re.sub(r"^ek\b", "one", x["n"], flags=re.I)
    if m(r"(?:tum|aap|tu|tame)\s+(?:mere\s+liye\s+)?(?:kya|shu)(?:\s+(?:kya|shu))?\s+(?:kar|kari)\s+(?:sakt[aei]|shak[oae]|sako)(?:\s+(?:ho|hai|cho|chho|che|chhe))?"):
        return "what can you do"
    if m(rf"{VOL}\s+{UP}"):
        return "volume up"
    if m(rf"{VOL}\s+{DOWN}"):
        return "volume down"
    if x := m(rf"stop\s?watch\s+(?:(?P<on>{START}|{RUN})|{STOP}|{CLOSE})"):
        return "start a stopwatch" if x["on"] else "stop the stopwatch"
    if x := m(r"(?:(?:mujhe|mane|muje)\s+)?(?:(?:(?P<h>\d{1,2}(?::\d{2})?)\s+(?:baje|vagya)|(?P<n>\d{1,3}|ek|do|teen)\s+(?P<u>ghante|ghanta|kalak|minute|minat))\s+(?:tak|sudhi|ke\s+liye)\s+)?(?:(?:mujhe|mane|muje)\s+)?"
              r"(?:disturb|pareshan|heran)\s+(?:(?:mat|na)\s+(?:karo|karna|kar|karta|karjo)|nahi\s+karna)"):
        n = {"ek": "1", "do": "2", "teen": "3"}.get((x["n"] or "").lower(), x["n"])
        return "don't disturb me" + (f" until {x['h']}" if x["h"] else f" for {n} {'minute' if x['u'].lower().startswith('min') else 'hour'}{'' if n == '1' else 's'}" if n else "")
    much = r"\s+(?:kitna|kitne|ketla|ketlu|kya)(?:\s+(?:hota|hoga|hua|hue|thay|thashe))?(?:\s+(?:hai|he|chhe|che))?"
    if x := m(rf"(?P<n>\d[\d,.]*(?:\s+(?:lakh|crore|hazaar|hazar))?)\s+(?:ka|ke|na|nu)\s+(?P<p>\d[\d.]*)\s*(?:%|percent|per\s+cent|taka)(?:{much})?"):
        return f"what is {x['p']}% of {re.sub('haza+r', 'thousand', x['n'])}"
    if x := m(rf"(?P<a>\d[\d,.]*)\s+(?P<o>guna|gunya|into|times|plus|minus|bhaag|bhagya|divided\s+by|[-+*/x])\s+(?P<b>\d[\d,.]*){much}"):
        return f"what is {x['a']} {dict(guna='times', gunya='times', bhaag='divided by', bhagya='divided by').get(x['o'].lower(), x['o'])} {x['b']}"
    if m(r"(?:ek\s+)?(?:sikka|coin)\s+(?:uchh?al(?:o|na|\s*do)|uchhalo|flip\s+karo|toss\s+karo)"):
        return "flip a coin"
    if m(rf"(?:is|aa|yeh?)\s+window\s+(?:ka|ki|no|nu)\s+(?:ek\s+)?screenshot\s+{TAKE}"):
        return "take a screenshot of this window"
    if m(r"(?:kya\s+)?(?:(?:mer[aie]|mar[aiou]|my)\s+)?(?:(?:laptop|pc|computer)\s+k[aei]\s+)?charger\s+(?:(?:theek|thik|sahi)\s+se\s+)?(?:nahi\s+)?(?:(?:kaam|kam)\s+(?:nahi\s+)?kar\s+rah[ai]|chal\s+rah[ai]|laga|lagela|chalu|connected|connect)(?:\s+(?:hua|hai|he|chhe|che|kya|ke|nahi|nathi))*"):
        return "is my charger working"
    if m(r"(?:kya\s+)?(?:(?:mer[aie]|mar[aiou]|my)\s+)?(?:laptop|pc|computer)\s+(?:charge|charging)\s+(?:(?:kyu|kyun|kyon|kem)\s+)?(?:(?:nahi|nathi)\s+)?(?:ho\s+rah[aei]|thay|thatu|thai\s+rahyu)(?:\s+(?:hai|he|chhe|che|kya|ke|nahi|nathi))*"):
        return "is my laptop charging"
    # why it is slow, how long the battery lasts (2026-12-25)
    if m(r"(?:(?:mer[aie]|mar[aiu]|ye|yeh|aa|apna)\s+)?(?:laptop|computer|pc|system)\s+(?:(?:itn[aie]|aatl[aiu]|bahut|bohot|bahu|kyu|kyun|kyon|kem)\s+)*(?:slow|dheem[aiou]|hang)(?:\s+(?:kyu|kyun|kyon|kem))?"
         r"(?:\s+(?:chal\s+rah[aie]|chale|ho\s+(?:raha|gaya|gayi)|thai\s+gay[ou]|thay))?(?:\s+(?:hai|he|chhe|che))?"):
        return "why is my laptop so slow"
    if m(r"(?:(?:mer[aie]|mar[aiu]|ye|yeh|aa|apna)\s+)?(?:internet|wi-?\s?fi|net)\s+(?:(?:itn[aie]|aatl[aiu]|bahut|bohot|bahu|kyu|kyun|kyon|kem|aaj)\s+)*(?:slow|dheem[aiou]|(?:nahi|nahin|nai|nathi)\s+(?:chal\w*|kaam\s+kar\w*|aa\s+rah[aei]|aav\w*)|chal\w*\s+(?:nahi|nahin|nai|nathi))"
         r"(?:\s+(?:kyu|kyun|kyon|kem|chal|chale|rah[aei]|ho|gaya|thai|gay[ou]))*(?:\s+(?:hai|he|chhe|che))?"):
        return "why is my internet so slow"
    if m(r"(?:(?:mer[aie]|mar[aiu])\s+)?(?:(?:laptop|pc|computer)\s+(?:k[aei]|n[aiou])\s+)?battery\s+(?:(?:itn[aie]|aatl[aiu]|bahut|bohot|bahu|jaldi|kyu|kyun|kyon|kem)\s+)+(?:khatam|khatm|khali|down|utar|utri|puri)(?:\s+(?:ho|thai|kyu|kyun|kyon|kem))*"
         r"(?:\s+(?:rah[aie]|jaat?[aie]|jay|jaay|jati|hoti|thay|gayi|gai))*(?:\s+(?:hai|he|chhe|che))?"):
        return "why is my battery draining so fast"
    if m(r"(?:(?:mer[aie]|mar[aiu]|ye|yeh|aa)\s+)?(?:laptop|computer|pc)\s+(?:(?:itn[aie]|aatl[aiu]|bahut|bohot|bahu|kyu|kyun|kyon|kem)\s+)+garam(?:\s+(?:kyu|kyun|kyon|kem|ho|thai|thay|rah[aie]|hota|jata|jay))*(?:\s+(?:hai|he|chhe|che))?"):
        return "why is my laptop so hot"
    if m(r"(?:ye|yeh|is|iss|aa)\s+error\s+(?:ko\s+|ne\s+)?(?:kaise|kem|kevi\s+rite)\s+(?:thik|theek|fix|solve|sahi|door)\s+(?:kar\w*)(?:\s+(?:hai|he|chhe|che))?"):
        return "how do I fix this error"
    if m(r"(?:ye|yeh|is|iss|aa)\s+error\s+(?:message\s+)?(?:(?:k[aei]|n[aiou])\s+)?(?:(?:matlab|arth)\s+)?(?:kya|shu|su|kyu|kyun|kyon|kem)(?:\s+(?:matlab|aa|aave|aavi|rah[aie]|dikha|hai|he|chhe|che))*"):
        return "what does this error mean"
    if m(r"(?:(?:mer[aie]|mar[aiu])\s+)?(?:(?:laptop|pc|computer)\s+(?:k[aei]|n[aiou])\s+)?battery\s+(?:(?:abhi|aur|haju|have)\s+)*(?:(?:kitn[aei]|ketl[aiou])\s+(?:der|time|samay|var|vaar|ghante|kalak)|kab\s+tak|kya\s+sudhi)\s+(?:aur\s+|tak\s+)?"
         r"(?:chalegi|chalega|chalshe|tikegi|tikshe|rahegi|raheshe)"):
        return "how long will the battery last"
    if m(r"(?:(?:mer[aie]|mar[aiu])\s+)?(?:(?:laptop|pc|computer)\s+(?:k[aei]|n[aiou])\s+)?(?:battery\s+(?:(?:abhi|haju|have)\s+)?(?:kitn[aei]|ketl[aiou])|(?:kitn[aei]|ketl[aiou])\s+battery)(?:\s+(?:bach[ai]|baki|baaki|left))?(?:\s+(?:hai|he|chhe|che))?"):
        return "how much battery is left"
    # a drive that is full, two windows side by side, the last PDF (2026-12-24)
    if x := m(r"(?:(?:mer[aie]|maru|mari)\s+)?(?:(?P<d>[a-z])\s+drive|disk|hard\s*disk|storage)\s+(?:(?:kyu|kyun|kyon|kem)\s+(?:itn[ai]\s+|aatl[iu]\s+)?(?:bhar[aiu]?(?:\s+(?:gay[ai]|gai))?|bharel[iu]|full(?:\s+ho\s+gay[ai])?)|"
              r"(?:mein|me|ma|par|pe)\s+(?:kya\s+(?:bhara|jagah\s+le\s+raha)|shu\s+bharelu))(?:\s+(?:hai|he|hain|chhe|che))?"):
        return f"why is my {x['d'].lower() + ' drive' if x['d'] else 'disk'} full"
    if x := m(rf"(?P<a>\S+(?:\s\S+)?)\s+(?:aur|or|ane|and)\s+(?P<b>\S+(?:\s\S+)?)\s+(?:ko\s+|ne\s+)?(?:side\s+by\s+side|aas\s*paas|baju\s*ma)\s+(?:(?P<o>{OPEN})|rakho|rakh\s*do|rakhjo|{DO})"):
        return f"{'open' if x['o'] else 'put'} {x['a']} and {x['b']} side by side"
    if x := m(rf"(?:(?:mer[aie]|maru|mari)\s+)?(?:aakhri|akhri|last|latest|chhell[iuo]|chell[iuo])\s+(?P<k>pdf|excel|word\s+file|zip|powerpoint|ppt)(?:\s+(?:file|ko|ne))?\s+{OPEN}"):
        return f"open the last {x['k'].lower()}"
    if x := m(rf"{VOL}\s+(?P<n>\d{{1,3}}|full|aadha|half)\s*(?:%|percent|per\s+cent|taka)?(?:\s+{IN})?\s+(?:set\s+)?(?:{DO}|rakho|rakh\s+do|rakhjo)"):
        n = {"full": 100, "aadha": 50, "half": 50}.get(x["n"].lower(), x["n"])
        return f"set volume to {n}" if int(n) <= 100 else None
    if m(rf"{LIT}\s+{UP}"):
        return "brightness up"
    if m(rf"{LIT}\s+{DOWN}"):
        return "brightness down"
    if x := m(rf"{LIT}\s+(?P<n>\d{{1,3}}|full)\s*(?:%|percent)?(?:\s+{IN})?\s+{DO}"):
        return "full brightness" if x["n"].lower() == "full" else f"set brightness to {x['n']}" if int(x["n"]) <= 100 else None
    if m(rf"(?:{VOL}\s+(?:band|bandh|mute|off)|mute|silent)\s+{DO}"):
        return "mute"
    if m(rf"(?:{VOL}\s+(?:chalu|unmute|on)|unmute)\s+{DO}"):
        return "unmute"
    if x := m(rf"(?:play\s+)?(?P<w>{MUSIC}|video|movie|film)(?:\s+(?:ko|ne))?\s+{STOP}|pause\s+{DO}"):
        return f"pause the {'video' if re.match('video|movie|film', x['w'] or '', re.I) else 'music'}"
    if (x := m(rf"(?:(?P<w>{MUSIC}|video)\s+)?(?:wapas|vapas|fir\s?se|phir\s?se|dobara|pachhu|resume)\s+(?:{PLAY}|{RUN}|{START}|(?P<do>{DO}))")) and (not x["do"] or x["w"] or "resume" in x[0].lower()):  # ("dobara karo": do what again? not said)
        return f"resume the {'video' if (x['w'] or '').lower() == 'video' else 'music'}"
    if m(r"(?:is|iss|aa|current)\s+(?:page|website|site|video)\s*(?:ka|ki|ko|ni|no|nu)\s+(?:link|url)\s+copy\s+(?:kar(?:o|do|\s+do|na|jo|iye)?|kari\s+do)"):
        return "copy the link of this page"
    if m(rf"(?:{MUSIC}|kuch\s+bhi)\s+(?:{PLAY}|{RUN}|{HEAR}|{START})"):
        return "play music"
    # reminders, timers, alarms: what to remember stays in the owner's words
    if x := m(rf"(?:(?P<b>.*?)\s+)?{REMIND}(?:\s+(?P<e>.+))?"):
        return _remind(x, own, a, words, line, now)
    if x := m(rf"(?:(?:mer[aei]|maru)\s+)?(?:(?P<n>.+?)(?:\s+(?:wal[aei]|waala|val[aiou]|ka|ki|n[uio])|(?<=\svagya)n[uio])\s+)?(?P<k>reminder|alarm|timer)\s+(?:(?:ko|ne)\s+)?(?P<to>.+?)\s+(?:(?:shift|move|change)\s+)?(?:{DO}|badha\s*(?:do|dena|o))"):
        whole = lambda t: (w := when(t, now)) and not (t[:w[1]] + t[w[2]:]).strip() and w[0].removeprefix("at ") or None  # one that is set, moved (2026-12-24)  # noqa: E731
        n = re.sub(r"\bvagya$", "vagye", x["n"] or "")
        way = re.search(r"\s+(?:(?P<early>pehle|pahle|jaldi)|aage|baad|late)$", x["to"], re.I)
        d = way and DUR.fullmatch(x["to"][:way.start()].strip())
        new = (f"{_lasts(d)} earlier" if way["early"] else f"by {_lasts(d)}") if d else f"to {t}" if (t := whole(x["to"])) else None
        if new:
            return " ".join(filter(None, ("move my", n and (whole(n) or n), x["k"].lower(), new)))
    if x := m(rf"(?:timer|(?P<d>.+?)\s+(?:(?:ka|ki|ke\s+liye|no|nu|mate)\s+)?timer)\s+(?:{RUN}|{START}|set\s+{DO}|muko|muki\s+do)(?:\s+(?P<e>.+?)(?:\s+(?:ka|ke\s+liye|mate))?)?"):
        d = DUR.fullmatch((x["d"] or x["e"] or "").strip())
        return f"set a timer for {_lasts(d)}" if d else None
    if x := m(rf"(?P<t>.+?)(?:\s+(?:ka|ki|ke\s+liye|nu|no|mate|ne))?\s+(?:alarm\s+(?:{RUN}|{START}|set\s+{DO}|muko|muki\s+do)|(?P<up>utha(?:na|\s*do|\s*dena|o)|jaga(?:na|\s*do|\s*dena|o|djo)|uthadjo))"):
        w = when(x["t"], now)
        if not w or x["t"][:w[1]].strip() or re.sub(r"\b(?:ka|ki|ke|ko)\b", "", x["t"][w[2]:]).strip():
            return None
        day, _, at = w[0].rpartition("at ")
        return None if not at else f"{'wake me up' if x['up'] else 'set an alarm' + ' for' * (not w[0].startswith('in '))} {('at ' if x['up'] else '') + at} {day.strip()}".strip()
    if x := m(rf"(?:mer[ae]\s+)?(?P<all>sab(?:hi|h)?\s+)?(?P<k>timer|alarm|reminder)s?\s+(?:{CLOSE}|{STOP}|(?P<gone>cancel\s+{DO}))"):
        return f"cancel all {x['k'].lower()}s" if x["all"] else f"{'cancel' if x['gone'] else 'stop'} the {x['k'].lower()}"  # ("alarm band karo" as it rings: remind.answer)
    # the screen
    if m(rf"(?:meri\s+|mera\s+|ek\s+)?(?:photo|photu|foto|selfie)\s+(?:{TAKE})"):
        return "take a photo"
    if m(rf"(?:ek\s+)?(?:screen\s?shot|screen\s+ka\s+photo|ss)\s+(?:{TAKE}|{DO})"):
        return "take a screenshot"
    if x := m(rf"(?P<k>light|dark)\s+(?:mode|theme)\s*(?:mein\s+)?(?P<v>{RUN}|{START}|{DO}|{CLOSE})"):
        on, off = x["k"].lower(), re.fullmatch(CLOSE, x["v"], re.I)
        return f"switch to {({'light': 'dark', 'dark': 'light'}[on]) if off else on} mode"
    if x := m(rf"(?:page\s+(?:ko\s+)?)?(?:thoda\s+)?(?P<d>neeche|niche|upar|up|down)\s+(?:thoda\s+)?(?:scroll\s+{DO}|jao|chalo)|(?:thoda\s+)?scroll\s+(?P<e>neeche|niche|upar|up|down)\s+{DO}|(?P<f>scroll)\s+{DO}"):
        return "scroll up" if re.match("up", x["d"] or x["e"] or "", re.I) else "scroll down"
    if m(r"(?:jo\s+)?files?\s+(?:tumne\s+|tune\s+|aapne\s+)(?:abhi\s+)?delete\s+(?:ki|kiya|kari|kiye)(?:\s+(?:thi|tha|hai|the))?\s+(?:wo|woh|vo|use|unhe)\s+(?:wapas|vapas)\s+(?:la|le\s*aa)\w*(?:\s+(?:do|dena))?"):
        return "bring back the files you deleted"
    if x := m(rf"(?:(?:maine|mene|mujh\s?se)\s+)?(?:(?P<l>last|aakhri|akhri)\s+)?(?:(?:jo|wo|woh)\s+)?(?P<k>file|photo|pdf|video|folder)\s+(?:(?:galti\s+se\s+)?delete\s+(?:ki|kiya|kari|kar\s+di|ho\s+gay[ia]|hui)(?:\s+(?:thi|tha|hai|he))?\s+)(?:(?:wo|woh|vo|use|usko)\s+)?(?:wapas|vapas)\s+(?:la|le\s*aa)\w*(?:\s+(?:do|dena))?"):
        return f"restore the {x['k'].lower()} i deleted"
    if m(rf"(?:wapas|vapas|peeche|piche|pachha|back)\s+(?:jao|chalo|{DO})"):
        return "go back"
    if m(rf"(?:ek\s+)?(?:naya|nayi|nai|navi|navu|new)\s+tab\s+(?:{OPEN}|{START}|banao)"):
        return "open a new tab"
    if x := m(rf"(?:(?:ye|yeh|is)\s+)?(?P<w>window|tab)(?:\s+ko)?\s+{CLOSE}"):
        return f"close the {x['w'].lower()}"
    if m(rf"(?:window|khidki)\s+(?:ko\s+)?(?:chh?oti|minimize|minimise|nani)\s+{DO}"):
        return "minimize the window"
    if m(rf"(?:window|khidki)\s+(?:ko\s+)?(?:badi|maximize|maximise|full\s*screen|moti)\s+{DO}"):
        return "maximize the window"
    # this PC's power (each still asks as it always does, but the lock)
    if m(rf"(?:{PC}\s+)?lock\s+{DO}|{PC}\s+lock\s+{DO}"):
        return "lock my PC"
    if m(rf"{PC}\s+(?:(?:band|bandh|shut\s?down|off)\s+{DO})|shut\s?down\s+{DO}"):
        return "shut down my computer"
    if m(rf"(?:{PC}\s+)?(?:restart|reboot)\s+{DO}|{PC}\s+(?:fir\s?se|phir\s?se|do?bara|dubara)\s+{START}"):
        return "restart my computer"
    if m(rf"{PC}\s+(?:sula{AUX}|(?:ko\s+)?sleep\s+(?:mein\s+|pe\s+|par\s+)?(?:daalo|dalo|{DO}))"):
        return "put the PC to sleep"
    # the owner's own lists (router._LIST): "shopping list mein doodh add karo", "meri to-do list dikhao"
    lst = r"(?:(?:mer[aei]|mar[aiu]|apn[aei])\s+)?(?P<l>shopping|grocery|to[\s-]?do|packing|wish|reading|watch|gift|guest)\s*-?list"
    if x := m(rf"{lst}\s+(?:dikhao|dikha\s*do|batao|bata\s*do|batavo|sunao|suna\s*do|padho|padh\s*do|vancho|{OPEN})|{lst.replace('<l>', '<l2>')}(?:\s+{IN}|_ma)\s+(?:(?:kya\s+)?kya(?:\s+kya)?|shu(?:\s+shu)?)(?:\s+(?:hai|he|chhe|che))?"):
        return f"what's on my {x['l'] or x['l2']} list"
    inn = rf"(?:\s+{IN}(?:\s+(?:se|thi))?|\s+(?:se|mathi)|_ma(?:thi)?)"
    put, off = rf"(?:add\s+{DO}|daa?l(?:o|na|\s*do|\s*dena)|jod(?:o|na|\s*do)|umer(?:o|jo|i\s+(?:do|dejo|aapo))|nakh(?:o|jo|i\s+(?:do|dejo))|{WRITE})", \
        rf"(?:hatao|hata\s*do|nikal(?:o|\s*do)|kaa?t(?:o|\s*do)|kadh(?:o|jo|i\s+nakho)|(?:remove|delete)\s+{DO})"
    if x := m(rf"{lst}{inn}\s+(?P<x>\S.*?)(?:\s+(?:ko|ne))?\s+(?:(?P<put>{put})|{off})") or \
            m(rf"(?P<x>\S.*?)\s+(?:(?:ko|ne)\s+)?{lst}{inn}\s+(?:(?P<put>{put})|{off})"):
        things = re.sub(r"\s+(?:aur|or|and|ane|और|અને)\s+", ", ", own(x, "x"))
        return None if _NOT.search(x["x"]) else f"{'add' if x['put'] else 'remove'} {things} {'to' if x['put'] else 'from'} my {x['l']} list"
    # writing, searching, playing somewhere: the words stay the owner's
    if x := m(rf"(?:(?P<app>[^\"“”]{{2,30}}?)\s+{IN}\s+)?(?P<x>\S.*?)\s+{WRITE}"):
        app = name(x["app"]) if x["app"] else None
        if x["app"] and not app or re.search(r"\b(?:kya|kisne|mat|nahi|nahin|code|email|mail|essay|story|kahani|kavita|poem|letter|message)\b|\b(?:ke|na)\s+(?:baare|bare|vishe)\b", x["x"], re.I):
            return None  # (something to be written for them, not typed: an AI's work)
        return f"type {own(x, 'x')}" + (f" in {app}" if app else "")
    if x := m(rf"(?P<s>{SITES})\s+{IN}\s+(?P<x>\S.*?)(?:\s+ko)?\s+(?P<v>{FIND}|{PLAY}|{RUN}|{HEAR}|dikhao|dikha\s*do)"):
        if not name(x["x"]):
            return None
        s, plays = {"yt": "YouTube"}.get(x["s"].lower(), x["s"]), not re.fullmatch(rf"{FIND}|dikhao|dikha\s*do", x["v"], re.I)
        if not plays:
            return f"search {s} for {own(x, 'x')}"
        song = _song(x, own)
        return None if s.lower() not in ("youtube", "spotify") else f"play {song} on {s}" if song else f"open {s}"
    if x := m(rf"(?:(?:web|net|internet|online)\s+{IN}\s+)?(?P<x>\S.*?)(?:\s+(?:ko|ke\s+baare\s+mein|vishe))?\s+{FIND}"):
        return f"search for {own(x, 'x')}" if name(x["x"]) and not re.fullmatch(r"(?:file|folder|photo|ye|yeh|isko|usko)s?", x["x"], re.I) else None
    if x := m(rf"(?P<x>\S.*?)\s+(?P<v>minimi[sz]e|maximi[sz]e|mute|unmute)\s+{DO}"):
        return f"{x['v'].lower()} {name(x['x'])}" if name(x["x"]) else None
    # apps, sites, songs
    if x := m(rf"(?P<x>\S.*?)(?:\s+(?:ko|ne))?\s+(?P<v>{OPEN}|{START}|{CLOSE})"):
        n = re.sub(r"(?:^|\s+)(?:(?:ph|f)ir(?:\s?se)?|do?bara|dubara|wapas|vapas)$", "", name(x["x"]) or "", flags=re.I)  # ("Chrome dobara kholo": again)
        if not n or re.search(r"\b(?:firewall|antivirus|defender|wi-?fi|bluetooth|light|lights|fan|ac|data|hotspot|location|notifications?|recording|focus)\b", n, re.I):
            return None  # (a switch, not a window)
        if re.search(r"\S\s+(?:pc|laptop|computer)$", n, re.I) and not re.match(r"(?:this|my)\s+\S+$", n, re.I):  # ("aaj raat laptop band karna" would close a window called "aaj raat laptop")
            return None
        if not re.fullmatch(OPEN, x["v"], re.I) and re.search(r"\b(?:downloads?|uploads?|meeting|call|order|update|subscription|task|kaam|work|server|file|photo)$", n, re.I):
            return None  # (something going on, not a window: "download band karo" would close an app called download)
        if re.match("hata", x["v"], re.I) and not _APPS.fullmatch(n):
            return None  # ("hatao" takes a window away, and a file too)
        n = re.sub(r"\s+(?:aur|ane|or)\s+", " and ", n, flags=re.I)  # ("Chrome aur Spotify band karo")
        return f"{'close' if re.fullmatch(CLOSE, x['v'], re.I) else 'open'} {n}"
    if x := m(rf"(?P<x>\S.*?)\s+(?P<v>{PLAY}|{RUN}|{HEAR})"):
        n = name(x["x"])
        if n and _APPS.fullmatch(n) and re.fullmatch(RUN, x["v"], re.I):
            return f"open {n}"
        song = _song(x, own) if n else None  # ("Kesariya bajao"; "… sunao" and "… lagao" only of a song: a joke is told, a lock is put)
        return f"play {song}" if song and (re.fullmatch(PLAY, x["v"], re.I) or re.search(rf"\b(?:{MUSIC})$", x["x"], re.I) or re.match(r"chala", x["v"], re.I)) else None
    return None


def _song(x, own):
    """"Arijit Singh ke gaane" -> "Arijit Singh songs"; "Kesariya wala gaana" -> "Kesariya"; a bare "gaana" -> ""."""
    said, mine = x["x"], own(x, "x").split()
    if re.fullmatch(MUSIC, said, re.I):
        return ""
    t = re.search(rf"\s+(?:(?P<of>ka|ke|ki|na|nu|no)\s+|(?:wala|wali|vaalu|valu)\s+)?(?:{MUSIC})$", said, re.I)
    if not t:
        return " ".join(mine)
    kept = " ".join(mine[:len(said[:t.start()].split())])
    return f"{kept} songs" if t["of"] else kept


def _remind(x, own, a, words, line, now):
    """The reminder's time and what for, from both sides of "yaad dilana" -> "remind me tomorrow at 7 am to …", or None without a time."""
    for side in ("b", "e"):
        said = x[side]
        w = when(said, now) if said else None
        if not w:
            continue
        start, mine = x.start(side), own(x, side).split()
        i, j = said[:w[1]].count(" "), len(said[:w[2]].split())
        keep = [mine[:i], mine[j:]]
        other = own(x, "e" if side == "b" else "b").split() if x["e" if side == "b" else "b"] else []
        what = " ".join([*(other if side == "e" else []), *keep[0], *keep[1], *(other if side == "b" else [])])
        what = re.sub(r"^(?:(?:mujhe|mane|ki|ke|k|ko|ka|कि|की|को|મને|કે)\s+)+|\s+(?:ke\s+liye|ka|ki|ke|ko|ne|nu|mate|ke\s+baare\s+mein|के\s+लिए|की|का|को|ને|નું|માટે)$", "", what, flags=re.I).strip()
        far = x["e" if side == "b" else "b"] or ""
        if what and any(_LEFT.search(part) for part in (said[:w[1]], said[w[2]:], far)):
            return f"remind me to {what} {UNSURE}"
        return f"remind me {w[0]} to {what}" if what else None
    if any(x[side] and _NO_TIME.search(x[side]) for side in ("b", "e")):  # (never on to a calendar or a chat, where it rings nowhere)
        return f"remind me to {' '.join(filter(None, (own(x, side) for side in ('b', 'e') if x[side])))} {UNSURE}"
    return None


_TEXTS = r"(?:e-?mail|mail|letter|chitt?hi|patra|application|arji|arzi|message|msg|poem|kavita|shayari|kahani|story|varta|nibandh|essay|speech|bhashan|caption|bio)"


def a_text(text):
    """"Mere boss ko email likho ki main aaj bimar hu": words to read, asked for in Hinglish, Hindi or Gujarati; no place to put them, nothing to send."""
    line = " ".join(roman(re.sub(r"\s+", " ", str(text or "")).strip()))
    return bool(re.fullmatch(rf"(?:\S+\s+){{0,8}}?{_TEXTS}\s+(?:\S+\s+){{0,6}}?(?!type){WRITE}(?:\s+(?:ki|ke|jisme|jis\s?mein|jema|that|saying)\s+\S.*|\s+\S.*?\s+(?:par|pe|upar))?[.!]?", line, re.I)) \
        and not re.search(r"\S@\S|\b(?:notepad|word|excel|whats\s?app|telegram|instagram|gmail|outlook|slack|isme|is\s?mein|yahan|yaha|ahiya|bhej\w*|mokl\w*|send|mat|nahi|na)\b", line, re.I)


def asks(text):
    """A question in Hindi, Hinglish or Gujarati (to be answered out loud): it has a question word that no order has."""
    return any(w.lower() in {"kya", "kyun", "kyu", "kyon", "kaise", "kaisa", "kaisi", "kaun", "kab", "kahan", "kitna", "kitne", "kitni", "shu", "kem", "ketla", "kyare"} for w in roman(text))


if __name__ == "__main__":  # python -m core.hinglish
    from core import router
    for said_, want_ in (("lease pdf mein deposit ke baare mein kya likha hai", "what does my lease pdf say"), ("last pdf ka summary do", "summarize the last pdf I downloaded"),
                         ("meri lease agreement pdf mein deposit kitna hai", "what does my lease agreement pdf say"), ("lease pdf ko hindi mein translate karo", "translate my lease pdf to hindi"),
                         ("lease pdf ma deposit ketli chhe", "what does my lease pdf say"), ("ye pdf mein kya hai", None), ("pdf kya hota hai", None)):  # (questions, no commands: router.about_file reads them)
        assert english(said_) == want_, (said_, english(said_))
    for said_, want_ in (("meri last screenshot ka naam login page rakh do", "rename my last screenshot to login page"), ("lease pdf ka naam lease 2025 kar do", "rename my lease pdf to lease 2025"), ("last photo delete karo", "delete my last photo"),
                         ("lease pdf hata do", "delete my lease pdf"), ("kal wali file kholo", "open the file I was working on yesterday")):
        assert english(said_) == want_ and router.exact(router.route(want_, [], "deepseek_harness", "Monday", "hermes")), (said_, english(said_))
    PAIRS = [
     ("meri last download mere phone par bhejo", "send me my last download"), ("mujhe meri last photo bhejo", "send me my last photo"), ("last screenshot mere mobile pe bhej do", "send me my last screenshot"),
     ("mujhe lease pdf bhejo", "send me my lease pdf"), ("मेरी आखिरी फोटो मेरे फोन पर भेजो", "send me my last photo"), ("મારો છેલ્લો ફોટો મારા ફોન પર મોકલો", "send me my last photo"), ("mujhe Amit ka number bhejo", None),
     ("lease pdf Amit ko bhejo", None), ("screenshot lo aur mere phone par bhejo", "take a screenshot and send it to my phone"), ("mummy ko last photo bhejo", None), ("phone se mummy ko pdf bhejo", None), ("mujhe Amit ko lease pdf bhejna hai", None), ("last photo bhejo", None),
     ("bluetooth settings kholo", "open bluetooth settings"), ("wifi ki settings kholo", "open wifi settings"), ("ब्लूटूथ की सेटिंग खोलो", "open bluetooth settings"), ("wallpaper badlo", "change my wallpaper"),
     ("mera wallpaper change karo", "change my wallpaper"), ("windows update check karo", "check for windows updates"), ("agli slide", "next slide"), ("agli slide pe jao", "next slide"), ("pichli slide", "previous slide"),
     ("आगे बढ़ो", None), ("अगली स्लाइड", "next slide"), ("આગળની સ્લાઇડ", "next slide"), ("slideshow shuru karo", "start the slideshow"), ("meri last photo dikhao", "open the last photo I took"),
     ("jo photo maine abhi li wo dikhao", "open the last photo I took"), ("મારો છેલ્લો ફોટો બતાવો", "open the last photo I took"), ("pichla screenshot kholo", "open my last screenshot"), ("meri photos dikhao", "show me my photos"),
     ("agle shukravaar ko kya date hai", "what's the date next Friday"), ("kal kya date hai", "what's the date tomorrow"), ("kal kya date thi", None), ("કાલે કઈ તારીખ છે", "what's the date tomorrow"),
     ("10 din baad kaunsi tarikh hogi", "what date is it in 10 days"), ("notepad mein barish par ek kavita likho", "write a poem in hindi about barish in notepad"), ("notepad kholo aur ek poem likho barish par", "write a poem about barish in notepad"), ("નોટપેડમાં વરસાદ પર કવિતા લખો", "write a poem in gujarati about વરસાદ in notepad"),
     ("Chrome kholo", "open Chrome"), ("Chrome khol do", "open Chrome"), ("zara Notepad kholna", "open Notepad"), ("Monday, WhatsApp kholo", "open WhatsApp"),
     ("Downloads folder kholo", "open Downloads folder"), ("mera downloads folder kholo", "open my downloads folder"), ("YouTube chalu karo", "open YouTube"), ("Chrome chalao", "open Chrome"),
     ("Chrome open karo", "open Chrome"), ("kholo Chrome", "open Chrome"), ("Chrome ko kholo na please", "open Chrome"), ("VS Code khol dena", "open VS Code"),
     ("Chrome band karo", "close Chrome"), ("Spotify band kar do", "close Spotify"), ("band karo Chrome", "close Chrome"), ("Notepad close karo", "close Notepad"), ("Chrome hata do", "close Chrome"), ("YouTube band karo", "close YouTube"), ("downloads folder band karo", "close downloads folder"),
     ("gaana bajao", "play music"), ("music chalao", "play music"), ("koi accha gaana lagao", "play music"), ("Arijit Singh ke gaane bajao", "play Arijit Singh songs"),
     ("Kesariya bajao", "play Kesariya"), ("Kesariya wala gaana lagao", "play Kesariya"),
     ("YouTube pe lofi chalao", "play lofi on YouTube"), ("youtube par lofi music laga do", "play lofi on youtube"), ("Spotify par Kesariya bajao", "play Kesariya on Spotify"),
     ("gaana band karo", "pause the music"), ("gaana roko", "pause the music"), ("music pause karo", "pause the music"), ("video rok do", "pause the video"),
     ("gaana wapas chalao", "resume the music"), ("agla gaana", "next song"), ("agla gaana lagao", "next song"), ("pichla gaana lagao", "previous song"),
     ("10 minute baad chrome band karo", "close chrome in 10 minutes"), ("10 minute baad pc shutdown karo", "shut down my computer in 10 minutes"), ("raat ko 11 baje laptop band karo", "shut down my computer at 11 pm"), ("good night, pc band karo", "shut down my computer"), ("aaj raat laptop band karna", None), ("my laptop band karo", "shut down my computer"), ("thanks ravi likho", "type thanks ravi"), ("10 se 15 minute mein pc band karo", None), ("shaam 6 baje lofi bajao", "play lofi at 6 pm"), ("chrome 10 minute baad band karo", "close chrome in 10 minutes"),
     ("9 baje ki news chalao", "play 9 baje ki news"), ("Das baje lofi bajao", "play lofi at 10"), ("Saadhe 5 baje lofi bajao", "play lofi at 5:30"),
     ("volume kam karo", "volume down"), ("brightness kam karo", "brightness down"), ("screen ki brightness badhao", "brightness up"), ("brightness 40 karo", "set brightness to 40"), ("awaaz badhao", "volume up"), ("awaaz thodi kam karo", "volume down"), ("volume thoda kam karo", "volume down"), ("thoda volume badhao", "volume up"), ("awaj thodo ochho karo", "volume down"), ("brightness thodi si kam karo", "brightness down"),
     ("phir se bolo", "say that again"), ("ek baar phir bolo", "say that again"), ("fari thi bolo", "say that again"), ("tumne kya kaha", "say that again"), ("tum kya kya kar sakte ho", "what can you do"), ("tame shu kari shako cho", "what can you do"), ("tum kya kar rahe ho", None), ("2 acre mein kitne square feet hote hain", "how many square feet in 2 acre"), ("ek acre ma ketla guntha thay", "how many guntha in one acre"), ("drawer mein kitne chamche hai", None), ("hum kya kar sakte hai", None), ("tum kya kya kar sakte ho?", "what can you do"), ("mera laptop slow kyun hai?", "why is my laptop so slow"),
     ("battery kitni hai?", "how much battery is left"), ("gaana band karu?", None), ("gaana band karo?", None), ("Chrome kholo?", None), ("तुम क्या क्या कर सकते हो", "what can you do"), ("phir se Chrome kholo bolo", None), ("mummy ne kya kaha", None),
     ("kuch gaana bajao", "play music"), ("kuch bhi bajao", "play music"), ("kuch kuch hota hai bajao", None), ("thoda music chalao", "play music"), ("thoda sa gaana laga do", "play music"), ("dobara karo", None), ("is page ka link copy karo", "copy the link of this page"), ("aa page ni link copy kari do", "copy the link of this page"), ("is link ko copy karo", None), ("gaana dobara karo", "resume the music"), ("resume karo", "resume the music"), ("volume zyada karo", "volume up"), ("volume 40 karo", "set volume to 40"),
     ("volume 30 percent par kar do", "set volume to 30"), ("awaaz full karo", "set volume to 100"), ("awaaz band karo", "mute"), ("mute karo", "mute"), ("awaaz chalu karo", "unmute"),
     ("band karo", "stop"), ("ruko", "stop"), ("bas karo", "stop"), ("chup ho jao", "be quiet"),
     ("screenshot lo", "take a screenshot"), ("screenshot le lo", "take a screenshot"), ("ek screenshot lelo", "take a screenshot"),
     ("recycle bin khali karo", "empty the recycle bin"), ("recycle bin saaf kar do", "empty the recycle bin"),
     ("laptop ko sone mat do", "keep my laptop awake"), ("laptop chalu rakho", "keep my laptop awake"),
     ("light mode karo", "switch to light mode"), ("dark mode laga do", "switch to dark mode"), ("dark mode band karo", "switch to light mode"),
     ("kal subah 7 baje yaad dilana doodh lana hai", "remind me tomorrow at 7 am to doodh lana hai"),
     ("har subah yaad dilana paani peena", "remind me every morning to paani peena"), ("har raat 10 baje yaad dilana dawai", "remind me every day at 10 pm to dawai"),
     ("kal subah chrome kholo", "open chrome tomorrow at 9 am"), ("roz raat chrome band karo", "close chrome every day at 8 pm"), ("kal chrome kholo", "open chrome tomorrow at 9 am"), ("har ghante mera mail check karo", "check my mail every hour"),
     ("notion connect karo", "connect Notion"), ("mera github connect kar do", "connect GitHub"), ("kya todoist connected hai", "is Todoist connected"),
     ("har subah news sunao", "tell me the news every day at 9 am"), ("kal 10 baje tea ka whiteboard banao", "make a whiteboard about tea tomorrow at 10"),
     ("mujhe kal subah 7 baje yaad dilana ki doodh lana hai", "remind me tomorrow at 7 am to doodh lana hai"),
     ("10 minute baad yaad dilana chai", "remind me in 10 minutes to chai"), ("aadhe ghante baad yaad dilana oven band karna", "remind me in 30 minutes to oven band karna"),
     ("shaam saadhe 5 baje yaad dilana gym", "remind me at 5:30 pm to gym"), ("raat 9 baje dawai yaad dilana", "remind me at 9 pm to dawai"),
     ("doodh lana hai kal subah yaad dila dena", "remind me tomorrow morning to doodh lana hai"), ("har roz raat 10 baje dawai lene ki yaad dilana", "remind me every day at 10 pm to dawai lene"),
     ("somvar ko 9 baje meeting yaad dilana", "remind me on Monday at 9 to meeting"), ("do ghante baad phone karna yaad dilana", "remind me in 2 hours to phone karna"),
     ("10 minute ka timer lagao", "set a timer for 10 minutes"), ("dedh ghante ka timer laga do", "set a timer for 90 minutes"), ("timer lagao 5 minute ka", "set a timer for 5 minutes"),
     ("subah 6 baje ka alarm lagao", "set an alarm for 6 am"), ("subah 6 30 baje uthao", "wake me up at 6:30 am"), ("kal subah 6:30 ka alarm lagao", "set an alarm for 6:30 am tomorrow"), ("kal subah 6 30 ka alarm lagao", "set an alarm for 6:30 am tomorrow"), ("kal subah 6 baje ka alarm lagao", "set an alarm for 6 am tomorrow"), ("mujhe subah 6 baje utha dena", "wake me up at 6 am"),
     ("shopping list mein doodh add karo", "add doodh to my shopping list"), ("meri shopping list dikhao", "what's on my shopping list"), ("shopping list mein kya hai", "what's on my shopping list"),
     ("shopping list me doodh aur bread daal do", "add doodh, bread to my shopping list"), ("doodh ko shopping list mein daalo", "add doodh to my shopping list"),
     ("shopping list se doodh hatao", "remove doodh from my shopping list"), ("to-do list mein bank ka kaam likho", "add bank ka kaam to my to-do list"),
     ("शॉपिंग लिस्ट में दूध डालो", "add दूध to my shopping list"), ("મારી શોપિંગ લિસ્ટ બતાવો", "what's on my shopping list"), ("શોપિંગ લિસ્ટમાં દૂધ ઉમેરો", "add દૂધ to my shopping list"),
     ("5 baje wala reminder 6 baje kar do", "move my 5 reminder to 6"), ("dawai wala reminder subah 10 baje kar do", "move my dawai reminder to 10 am"), ("mera alarm 7 baje kar do", "move my alarm to 7"),
     ("alarm 10 minute aage badha do", "move my alarm by 10 minutes"), ("reminder ko kal shaam 6 baje shift karo", "move my reminder to tomorrow at 6 pm"), ("5 વાગ્યાનું રિમાઇન્ડર 6 વાગ્યે કરી દો", "move my 5 reminder to 6"), ("5 बजे वाला रिमाइंडर 6 बजे कर दो", "move my 5 reminder to 6"), ("timer band karo", "stop the timer"), ("alarm band karo", "stop the alarm"), ("sab alarm band karo", "cancel all alarms"), ("alarm cancel karo", "cancel the alarm"), ("mere reminders dikhao", "show my reminders"),
     ("Google pe weather search karo", "search Google for weather"), ("mausam search karo", "search for mausam"), ("youtube pe python tutorial dhoondo", "search youtube for python tutorial"),
     ("Notepad mein hello likho", "type hello in Notepad"), ("hello type karo", "type hello"), ("neeche scroll karo", "scroll down"), ("upar jao", "scroll up"), ("wapas jao", "go back"),
     ("Chrome dobara kholo", "open Chrome"), ("Notepad phir se kholo", "open Notepad"), ("ક્રોમ ફરીથી ખોલો", "open Chrome"),
     ("computer lock karo", "lock my PC"), ("PC band karo", "shut down my computer"), ("computer restart karo", "restart my computer"),
     ("PC dobara chalu karo", "restart my computer"), ("पीसी दोबारा चालू करो", "restart my computer"), ("લેપટોપ બંધ કરો", "shut down my computer"),  # ("close laptop", 12-24)
     ("મારું લેપટોપ બંધ કરો", "shut down my computer"), ("લેપટોપ લોક કરો", "lock my PC"), ("લેપટોપ રીસ્ટાર્ટ કરો", "restart my computer"),
     ("london mein kitne baje hain", "what time is it in london"), ("abhi new york mein kya time hai", "what time is it in new york"), ("maine aaj kya kiya", "what did I do today"),
     ("battery 20 percent ho jaye to batana", "tell me when my battery is at 20 percent"), ("jab battery full ho jaye to mujhe batana", "tell me when my battery is full"), ("download ho jaye to bata dena", "tell me when the download is done"),
     ("purane screenshots delete karo", "delete my old screenshots"), ("ye page mere phone par bhejo", "send this page to my phone"), ("isko translate karo", "translate this"), ("isse hindi me translate karo", "translate this to Hindi"),
     ("isko hindi me translate karo", "translate this to Hindi"), ("ye text english mein translate karo", "translate this text to English"), ("ise chhota karo", "make this shorter"), ("spelling theek karo", "fix the spelling"),
     ("aaj maine kya download kiya", "what did I download today"), ("is hafte maine kya download kiya", "what did I download this week"), ("mera antivirus on hai kya", "is my antivirus on"), ("firewall chalu hai", "is my firewall on"),
     ("ek ghante ke liye notifications band karo", "stop notifications for 1 hour"), ("notifications 6 baje tak band karo", "stop notifications until 6"), ("kitna battery bacha hai aur time kya hua hai", "how much battery is left and what time is it"),
     ("kal maine kya kiya", "what did I do yesterday"), ("aaje me shu karyu", "what did I do today"), ("mic chal raha hai kya", "is my mic working"), ("mera mic kaam kar raha hai", "is my mic working"),
     ("mera aakhri note padho", "read my last note"), ("mera last download kahan hai", "where is my last download"), ("clipboard saaf karo", "clear my clipboard"), ("maine isse pehle kya copy kiya tha", "what did I copy before this"),
     ("wifi band karo", "turn off wifi"), ("bluetooth chalu karo", "turn on bluetooth"), ("mera wifi on karo", "turn on wifi"),
     ("is folder mein kya hai", "what's in this folder"), ("downloads folder mein kya hai", "what's in my downloads"), ("mere downloads mein kitni files hain", "how many files are in my downloads"), ("is file ko delete kar do", "delete this file"),
     ("is folder ko date se sort karo", "sort this folder by date"), ("downloads ko size ke hisab se sort karo", "sort my downloads by size"), ("naam se sort karo", "sort this folder by name"), ("bade icons dikhao", "show large icons"),
     ("is folder ke saare khali folder delete karo", "delete all empty folders in this folder"), ("downloads ki sabse badi file kholo", "open the biggest file in my downloads"), ("downloads mein sabse purani file kaunsi hai", "what is the oldest file in my downloads"),
     ("is folder ke saare photos select karo", "select all the photos in this folder"), ("ek folder upar jao", "go up one folder"), ("is document mein kitne words hai", "how many words are in this document"), ("is file ka shortcut desktop pe banao", "make a shortcut of this file on my desktop"),
     ("yahan naya folder banao", "make a new folder here"), ("maine last kya delete kiya", "what did i delete last"), ("sabse badi file kaunsi hai", None), ("meri shaadi ki date se pehle", None),
     ("ye file delete karo", "delete this file"), ("is file ka naam March Bill kar do", "rename this file to March Bill"), ("is folder ko zip kar do", "zip this folder"), ("downloads folder zip karo", "zip my downloads folder"),
     ("ye file mere phone pe bhejo", "send this file to my phone"), ("is folder mein kya karna hai", None), ("ye file kholo", "open this file"), ("is folder ko kholo", "open this folder"), ("is file mein kya likha hai", "what's in this file"), ("is file mein kya hai", "what's in this file"),
     ("ye file padho", "read this file"), ("is file ka summary do", "summarize this file"), ("is file ko summarize karo", "summarize this file"), ("is page ko notes mein daal do", "add this page to my notes"), ("ye page mere notes mein save karo", "add this page to my notes"),
     ("is folder ka backup banao", "make a backup of this folder"), ("is file ki copy bana do", "make a copy of this file"), ("in files ke naam copy karo", "copy the names of these files"), ("is folder ki saari files ke naam copy karo", "copy the names of the files in this folder"), ("in files ka total size kitna hai", "what's the total size of these files"),
     ("last 3 photos dikhao", "show me my last 3 photos"), ("mere last teen screenshots delete kar do", "delete my last 3 screenshots"), ("chhella be photos kholo", "open my last 2 photos"), ("last 2 photos mere phone pe bhejo", "send my last 2 photos to my phone"), ("browsing history clear kar do", "clear my browsing history"),
     ("chrome ka cache", None), ("cookies delete karo", "delete my cookies"), ("is page ko pdf mein save karo", "save this page as a pdf"), ("meri photos kitni jagah le rahi hain", "how much space do my photos take"), ("last 3 message dikhao", None),
     ("last week ki photos delete kar do", "delete my photos from last week"), ("kal ke screenshots hata do", "delete my screenshots from yesterday"), ("gaya hafta na photos delete kari do", "delete my photos from last week"), ("aaj jo download kiya wo sab delete kar do", "delete everything i downloaded today"),
     ("last week ki photos dikhao", "show me my photos from last week"), ("kal ki photos dikhao", "show me my photos from yesterday"), ("aaj ke screenshots dikhao", "show me my screenshots from today"), ("gaya hafta na photos batavo", "show me my photos from last week"),
     ("diwali ki photos dikhao", "show me my photos from diwali"), ("pichle hafte kitni photos li", "how many photos did i take last week"), ("ye pdf print karo", "print this pdf"), ("isko print karo", "print this"), ("is file ki 2 copy print karo", "print 2 copies of this file"), ("aa file print karo", "print this file"),
     ("last download ki hui pdf print karo", "print the last pdf i downloaded"), ("पिछले हफ्ते की फोटो दिखाओ", "show me my photos from last week"), ("ગયા અઠવાડિયાના ફોટા બતાવો", "show me my photos from last week"), ("ગઈકાલના ફોટા બતાવો", "show me my photos from yesterday"), ("यह पीडीएफ प्रिंट करो", "print this pdf"), ("આ ફાઇલ પ્રિન્ટ કરો", "print this file"),
     ("kal ki meeting dikhao", None), ("ye gaana print hai kya", None),
     ("downloads se duplicate files delete kar do", "delete the duplicate files in my downloads"), ("is zip mein kya hai", "what's inside this zip"), ("is excel file mein kitni rows hain", "how many rows are in this excel file"), ("in csv files ko merge karo", "combine these csv files"),
     ("is file ke naam mein aaj ki date jod do", "add today's date to the name of this file"), ("in photos ke naam mein goa add karo", "add goa to the names of these photos"), ("is file ka naam kya hai", None),
     ("do folder upar jao", "go up two folders"), ("wifi ka password kya hai", "what's the wifi password"), ("mera internet kaunsi app use kar rahi hai", "which app is using the internet"), ("mera password kya hai", None),
     ("ye file kisne banayi", "who made this file"), ("ye document kis app se bana hai", None), ("ye photo kis app se banayi hai", "which program made this photo"), ("ye file kahan se download ki thi", "where did this file come from"), ("kya ye file safe hai", "is this file safe"), ("is file mein virus hai kya", "is this file safe"),
     ("ye file maine last kab kholi thi", "when did i last open this file"), ("is file ka naam copy karo", "copy the name of this file"), ("in do files ko compare karo", "compare these two files"), ("kya ye dono files same hain", "compare these two files"), ("hidden files dikhao", "show hidden files"), ("hidden files chhupao", "hide hidden files"),
     ("file extension dikhao", "show file extensions"), ("yahan terminal kholo", "open terminal here"), ("downloads mein powershell kholo", "open powershell in my downloads"), ("terminal kholo", "open terminal"), ("is photo ko blur karo", "blur this photo"), ("is photo ko thoda blur kar do", "blur this photo a little"), ("is photo par happy birthday likho", "write happy birthday on this photo"),
     ("in photos ko side by side rakho", "put these photos side by side"), ("is pdf mein page number daalo", "add page numbers to this pdf"), ("ye file kisne dekhi", None), ("is photo ke baare mein likho", None),
     ("is file mein kya karna hai", None), ("is photo ko chhota karo", "make this photo smaller"), ("ye pdf compress kar do", "make this pdf smaller"), ("is video ko chhota karo", "make this video smaller"), ("is video se audio nikal do", "extract the audio from this video"), ("is video ki awaaz hata do", "remove the sound from this video"),
     ("is video ko mp3 bana do", "convert this video to mp3"), ("is video ko 0:10 se 0:40 tak kaat do", "trim this video from 0:10 to 0:40"), ("is photo ko delete karo", "delete this photo"), ("is photo ko square mein crop karo", "crop this photo to a square"), ("is photo ko crop karo", "crop this photo"), ("is photo ko thoda bright karo", "make this photo a little brighter"),
     ("is photo ko dark kar do", "make this photo darker"), ("in photos ko passport size bana do", "crop these photos to passport size"), ("in videos ko jod do", "merge these videos"), ("in photos ka collage bana do", "make a collage of these photos"), ("in photos ka video bana do", "make a slideshow from these photos"), ("is video ko flip karo", "flip this video"), ("screen ko bright karo", None), ("is pdf ko documents mein daal do", "move this pdf to documents"),
     ("ye video desktop pe copy karo", "copy this video to desktop"), ("is photo ka naam beach rakh do", "rename this photo to beach"), ("is video ko music mein sunao", None), ("ye video kaisa hai", None), ("is video ko band karo", None), ("is image ka size kam karo", "make this image smaller"),
     ("is photo se text nikalo", "extract the text from this photo"), ("is photo ka text copy karo", "copy the text from this photo"), ("in photos mein se text nikal do", "extract the text from these photos"), ("is pdf ko word mein convert karo", "convert this pdf to word"),
     ("aa pdf mathi text kadho", "extract the text from this pdf"), ("is pdf ko split karo", "split this pdf"), ("is pdf ke pages alag alag karo", "split this pdf"), ("is photo ko text mein badal do", "convert this photo to text"),
     ("is photo ko jpg mein convert karo", "convert this photo to jpg"), ("is file ko pdf bana do", "convert this file to pdf"), ("in pdfs ko merge karo", "merge these pdfs"), ("in photos ko ek pdf mein jod do", "merge these photos"),
     ("in photos ka ek pdf banao", None), ("is photo ko ghuma do", "rotate this photo"), ("is photo ko left ghumao", "rotate this photo to the left"), ("is folder mein kitne photos hain", "how many photos are in this folder"),
     ("is photo ko wallpaper bana do", "set this photo as my wallpaper"), ("in photos ko naye folder trip mein daalo", "move these photos into a new folder called trip"), ("downloads ki saari pdf documents mein daal do", "move all the pdfs in my downloads to documents"),
     ("downloads se saari zip files delete karo", "delete all the zip files in my downloads"), ("saari photos delete karo", None),
     ("jo file tumne delete ki wo wapas lao", "bring back the files you deleted"), ("maine jo photo delete ki wo wapas lao", "restore the photo i deleted"),
     ("downloads mein kitni pdf hai", "how many pdfs are in my downloads"), ("photo chhota hai", None), ("ye photo kaisi hai", None),
     ("mera last download delete karo", "delete my last download"), ("stopwatch shuru karo", "start a stopwatch"), ("stopwatch band karo", "stop the stopwatch"), ("sikka uchhalo", "flip a coin"), ("mujhe 5 baje tak disturb mat karo", "don't disturb me until 5"), ("ek ghante tak disturb mat karna", "don't disturb me for 1 hour"), ("mujhe disturb mat karo", "don't disturb me"), ("mera aakhri note delete karo", "delete my last note"), ("spotify ki awaaz 30 kar do", "set the volume of spotify to 30"), ("spotify ki awaaz kam karo", "turn spotify down"), ("chrome ki awaaz band karo", "mute chrome"), ("2340 ka 17 percent kitna hota hai", "what is 17% of 2340"), ("25 guna 4 kitna hota hai", "what is 25 times 4"),
     ("5 plus 7 kitna hota hai", "what is 5 plus 7"),
     ("is window ka screenshot lo", "take a screenshot of this window"), ("C drive kyun bhari hai", "why is my c drive full"), ("c drive mein kya bhara hai", "why is my c drive full"),
     ("disk kyun full hai", "why is my disk full"), ("laptop itna slow kyun chal raha hai", "why is my laptop so slow"), ("mera laptop slow kyun hai", "why is my laptop so slow"),
     ("maru laptop kem slow chale chhe", "why is my laptop so slow"), ("mera internet slow kyu hai", "why is my internet so slow"), ("wifi kyu nahi chal raha", "why is my internet so slow"), ("internet kem slow chhe", "why is my internet so slow"), ("net chaltu nathi", "why is my internet so slow"), ("wifi band karo", "turn off wifi"),
     ("battery kitni hai", "how much battery is left"), ("battery itni jaldi kyun khatam ho rahi hai", "why is my battery draining so fast"), ("mari battery kem jaldi utri jay chhe", "why is my battery draining so fast"),
     ("laptop itna garam kyun ho raha hai", "why is my laptop so hot"), ("phone ki battery jaldi khatam ho rahi hai", None), ("laptop ki battery kitni bachi hai", "how much battery is left"), ("battery ketli chhe", "how much battery is left"), ("kitni battery baki hai", "how much battery is left"),
     ("phone ki battery kitni hai", None), ("battery kitne ki hai", None), ("battery kitni badi hai", None), ("battery kitni der chalegi", "how long will the battery last"), ("battery ketlo time chalshe", "how long will the battery last"), ("chrome aur notepad side by side rakho", "put chrome and notepad side by side"), ("aakhri pdf kholo", "open the last pdf"), ("mera agla alarm kab hai", "what's my next alarm"),
     ("mera internet chal raha hai kya", "is my internet working"), ("15 august 2027 ko kaunsa din hai", "what day is 15 august 2027"), ("diwali kab hai", "when is diwali"), ("holi kyare chhe", "when is holi"), ("diwali mein kitne din baaki hai", "how many days until diwali"), ("diwali ki party kab hai", None), ("christmas mein kitne din baaki hai", "how many days until christmas"),
     ("har mahine 5 tareekh ko rent bharna yaad dilana", "remind me every month on the 5th to rent bharna"), ("har mahine ki 1 tareekh ko subah 9 baje EMI yaad dilana", "remind me every month on the 1st at 9 am to EMI"),
     ("15 tareekh ko bill bharna yaad dilana", "remind me on the 15th to bill bharna"), ("हर महीने 5 तारीख को किराया याद दिलाना", "remind me every month on the 5th to किराया"), ("દર મહિને 5 તારીખે ભાડું યાદ કરાવજો", "remind me every month on the 5th to ભાડું"),
     ("દરરોજ રાત્રે 9 વાગ્યે દવા યાદ કરાવજો", "remind me every day at 9 pm to દવા"), ("સોમવારે 9 વાગ્યે મીટિંગ યાદ કરાવજો", "remind me on Monday at 9 to મીટિંગ"), ("દર સોમવારે 9 વાગ્યે મીટિંગ યાદ કરાવજો", "remind me every Monday at 9 to મીટિંગ"),
     ("10 minute timer lagao", "set a timer for 10 minutes"), ("10 મિનિટનો ટાઈમર મૂકો", "set a timer for 10 minutes"), ("weekend pe car dhona yaad dilana", "remind me on Saturday to car dhona"), ("har ghante paani peena yaad dilana", "remind me every hour to paani peena"), ("har 30 minute mein stretch karna yaad dilana", "remind me every 30 minutes to stretch karna"),
     ("har hafte somvar ko 9 baje report yaad dilana", "remind me every Monday at 9 to report"), ("somvar se shukravar subah 8 baje standup yaad dilana", "remind me every weekday at 8 am to standup"),
     ("3 january 2027 ko subah 9 baje rent yaad dilana", "remind me on 3 January 2027 at 9 am to rent"), ("har saal 3 march ko asha ko wish karna yaad dilana", "remind me every year on 3 March to asha ko wish karna"),
     ("har mahine ke aakhri din invoice bhejna yaad dilana", "remind me on the last day of every month to invoice bhejna"), ("દર કલાકે પાણી યાદ કરાવજો", "remind me every hour to પાણી"),
     ("subah 9 baje aur raat 9 baje dawai yaad dilana", "remind me to aur raat 9 baje dawai at a time I can't read"), ("har do din mein paudhe ko paani dena yaad dilana", "remind me to har do din mein paudhe ko paani dena at a time I can't read"),
("full screen karo", "go full screen"), ("is page ko hindi me translate karo", "translate this page to hindi"), ("ye page gujarati mein samjhao", "summarize this page in gujarati"),
     ("100 dollar kitne rupaye hai", "convert 100 dollar to rupees"), ("aaj dollar ka rate kya hai", "what's the dollar rate today"), ("time kya hua hai", "what time is it"), ("kitne baje hain?", "what time is it"), ("window chhoti karo", "minimize the window"), ("Chrome minimize karo", "minimize Chrome"),
     ("naya tab kholo", "open a new tab"), ("tab band karo", "close the tab"),
     ("Chrome kholo aur YouTube pe lofi chalao", "open Chrome and play lofi on YouTube"), ("Notepad kholo aur hello likho", "open Notepad and type hello"),
     # Devanagari
     ("क्रोम खोलो", "open Chrome"), ("मंडे, क्रोम खोलो।", "open Chrome"), ("गाना बजाओ", "play music"), ("आवाज़ कम करो", "volume down"), ("यूट्यूब पर लोफी चलाओ", "play लोफी on YouTube"), ("बंद करो", "stop"),
     ("नोटपैड बंद करो", "close Notepad"), ("स्क्रीनशॉट लो", "take a screenshot"), ("कल सुबह 7 बजे याद दिलाना दूध लाना है", "remind me tomorrow at 7 am to दूध लाना है"),
     ("१० मिनट का टाइमर लगाओ", "set a timer for 10 minutes"), ("नोटपैड में नमस्ते लिखो", "type नमस्ते in Notepad"), ("समय क्या हुआ है", "what time is it"), ("गाना रोको", "pause the music"),
     ("वाईफाई बंद करो", "turn off wifi"), ("ब्लूटूथ चालू करो", "turn on bluetooth"), ("मैंने आज क्या किया", "what did I do today"), ("मेरा आखिरी नोट पढ़ो", "read my last note"),
     # Gujarati
     ("વાઇફાઇ બંધ કરો", "turn off wifi"),
     ("Chrome kholo ne", "open Chrome"), ("Chrome bandh karo", "close Chrome"), ("geet vagado", "play music"), ("awaj ochho karo", "volume down"), ("awaj vadharo", "volume up"),
     ("kale savare 7 vagye yaad karavjo doodh levanu", "remind me tomorrow at 7 am to doodh levanu"), ("ક્રોમ ખોલો", "open Chrome"), ("ગીત વગાડો", "play music"), ("અવાજ ઓછો કરો", "volume down"),
     ("કાલે સવારે 7 વાગ્યે યાદ કરાવજો દૂધ લેવાનું", "remind me tomorrow at 7 am to દૂધ લેવાનું"), ("ketla vagya", "what time is it"), ("aaj kaunsi tareekh hai", "what's the date today"), ("aaje kai tarikh chhe", "what's the date today"), ("aaj kya din hai", "what day is it"), ("c drive mein kitni jagah hai", "how much space is left on my c drive"),
     ("kaunsa app zyada battery kha raha hai", "which app is using the most battery"), ("copy karo", "copy this"), ("paste kar do", "paste it"), ("chrome kholje", "open chrome"), ("mara laptop ne lock karo", "lock my PC"), ("copy karo ye file desktop par", None), ("aaj meeting kya hai", None),
    ]
    NEG = ["aaj kya hai", "kal kya karna hai", "usne aaj kya kiya", "mic kahan hai",
     "notifications band karo", "usne kya download kiya", "antivirus kya hai",
     "do it", "do it again", "open the band page", "play the band Kaleo", "play Band Baaja Baaraat", "what do you do", "the man on the roof", "to do list", "add milk to my to do list", "lo and behold", "open Chrome",
     "close Notepad", "play lofi on YouTube", "set a timer for 10 minutes", "stop", "type hello in Notepad", "remind me at 5 to call", "make it do that", "main screen", "who is Karo", "karo", "kar do", "open karo", "kholo", "bajao",
     "Paanch baje meeting hai", "kya haal hai", "kaise ho", "mujhe Chrome pasand hai", "maine Chrome kholo bola tha", "usne gaana band kar diya", "Chrome kyun nahi khul raha", "gaana kisne gaya", "translate kholo to English",
     "what does band karo mean", "type \"Chrome kholo\"", "mat kholo", "Chrome mat kholo", "Chrome band mat karo", "Chrome na kholo", "kal main bank gaya tha", "write kal subah in Notepad", "tell me about Diwali", "accha theek hai",
     "ek chutkula sunao", "wifi close karo", "wifi hatao", "bhai kya chal raha hai", "ek email likho", "essay likho", "kal yaad hai", "mujhe yaad hai kal ka match", "7 baje", "Rahul ko phone karo",
     "are koi baat nahi tu chal aur tere chacha kaun hai sara khana", "agla bus stop par normal bhi koi kela orange hai B7 install kar do zero simple table",
     "thoda problem hai", "Tumhare padosi log tumhare ghar thodi hai bacche upar hai", "Raju Somwar Mangalwar hai", "Aaj rang match karo na", "Haan to kal main gaana band kar rahi thi chalo", "aap batao",
     "क्या हाल है", "Gold pass, अब 500. हाँ ये Gold pass है", "Bye bye, આપી દેવાની છે. એ રીતે નક્કી કરી દેજે", "download karo", "delete karo",
           "download band karo", "meeting band karo", "ye file hata do", "photo hatao", "order band karo", "wifi kholo"]
    for said in ("mere boss ko email likho ki main aaj bimar hu", "ek poem likho barish par", "barish par ek kavita likho", "मेरे बॉस को ईमेल लिखो कि मैं आज बीमार हूँ", "leave application likho"):
        assert a_text(said), said
    for said in ("whatsapp par message likho ki main late hu", "ek message likho aur Amit ko bhej do", "notepad mein barish par ek kavita likho", "hello likho", "email mat likho", "mere email dikhao", "message type karo hello"):
        assert not a_text(said), said
    for said, want in PAIRS:
        got = english(said)
        assert got == want, (said, got, want)
        if want:
            for part in router.two_parts(want) or (want,):  # (two of two kinds are done one after the other: Monday._in_turn)
                d = router.route(part, [], "deepseek_harness", "Monday", "hermes")
                assert router.exact(d) or router.this_text(part) or router.about_file(part), ("the rules don't take this English as an exact command", part, d["intent"], d.get("rule"))
    for said in NEG:
        assert english(said) is None, (said, english(said))
    now = datetime(2026, 12, 23, 15, 0).timestamp()
    for said_, want_ in (("har subah mera mail check karna band karo", "stop checking my mail every day at 9 am"), ("roz subah news sunana band karo", "stop telling me the news every day at 9 am"), ("har subah chrome kholna band karo", "stop opening chrome every day at 9 am"),
                         ("roz subah 9 baje chrome kholna band karo", "stop opening chrome every day at 9 am"), ("har ghante mail check karna band karo", "stop checking my mail every hour"), ("mera mail check karna band karo", "stop checking my mail"),
                         ("kal subah alarm band karo", "cancel the alarm for tomorrow")):
        assert english(said_, now) == want_, (said_, english(said_, now))
    assert english("tea pe detail mein research karo", now) == "research tea in detail" and english("aaj ki news sunao", now) == "tell me the news" and english("kal ho na ho bajao", now) is None  # (a song, for Jev: not "ho na ho" tomorrow)
    assert english("parso shaam 6 baje bank yaad dilana", now) == "remind me on 25 December at 6 pm to bank"
    assert [english(f"{x} panch vagye doodh yaad karavje", now) for x in ("sadha", "saada", "sadhe", "saadhe")] == ["remind me at 5:30 to doodh"] * 4
    assert english("agle friday ko yaad dilana bill bharna hai", now) == "remind me next Friday to bill bharna hai" and english("mane 10 minute pachhi yaad karavje", now) == english("mane 10 minute pachhi yaad karavjo", now)
    assert english("har somvar 9 baje office yaad dilana") == "remind me every Monday at 9 to office" and english("dhai ghante baad yaad dilana x") == "remind me in 150 minutes to x"
    assert english("Chrome aur Spotify band karo") == "close Chrome and Spotify" and english("tera aur mera bajao") == "play tera aur mera"
    assert asks("mausam kaisa hai") and asks("ये क्या है") and not asks("Chrome kholo") and not asks("open Chrome")
    for _t in ("is pdf ko delete karo", "ye pdf hata do", "sab pdf delete karo", "is document ka naam report rakh do"):  # ("this pdf", "all": no file is called that)
        assert not re.match(r"(?:delete|rename) my", english(_t) or ""), (_t, english(_t))
    assert english("mera lease pdf delete karo") == "delete my lease pdf", english("mera lease pdf delete karo")
    print(f"hinglish self-check: OK ({len(PAIRS)} commands in three languages, {len(NEG)} sentences left alone)")
