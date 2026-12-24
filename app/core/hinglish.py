"""Hinglish, Hindi and a little Gujarati, read as the English commands the rules already know ("Chrome kholo" -> "open Chrome").

A small grammar of Monday's own, not a translator: the whole sentence has to be one command (or several joined by "aur"), its verb one nobody
says by accident; anything else is None and goes where it went before (Jev, the chat: both read Hindi themselves). router.route() keeps the
English only when it is an exact command, so this can add a command and never change an English one. What is to be typed, searched, played or
remembered stays in the owner's own words and script. Self-check: python -m core.hinglish
"""
import re
from datetime import datetime, timedelta

# Devanagari and Gujarati words -> how the grammar below spells them. Whole words only; any other word stays as it is (a song, a name).
SCRIPT = dict(p.split("=") for p in """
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
""".split())
_DIGITS = {ord(c): str(i % 10) for i, c in enumerate("०१२३४५६७८९૦૧૨૩૪૫૬૭૮૯")}

DO = r"(?:kar\s*(?:do|de|dena|dijiye|dijiyega)|karo|karna|kariye|kijiye|kijiega|karjo|kari\s+(?:do|de|dejo|aapo|apo|nakho)|kro|kardo|kar)"  # "karo", "kar do", Gujarati "kari do"
AUX = r"(?:\s*(?:do|de|dena|dijiye|dijiyega))"
OPEN = rf"(?:khol(?:o|na|iye|jo|do|{AUX[3:-1]})?|kholi\s+(?:do|de|dejo|aapo|apo|nakho)|open\s+{DO})"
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
REMIND = r"(?:yaad\s+(?:dila(?:na|o|ye|iye|iyega|\s*do|\s*de|\s*dena)|dilwa(?:na|o|\s*do|\s*dena)|kara(?:na|o|vjo|vo|\s*do)|karwa(?:na|o|\s*do)|apavjo|apavo|devdavjo|devdavo)|remind\s+" + DO + ")"
IN = r"(?:pe|par|per|pr|upar|mein|me|main|ma)"  # on / in
MUSIC = r"(?:koi\s+)?(?:(?:achha|accha|acha|sara|saru|ek)\s+)?(?:gaana|gana|gaane|gane|songs?|music|geet|gito|sangeet)"
LIT = r"(?:(?:screen\s+(?:ki|ni)\s+)?(?:brightness|roshni)(?:\s+(?:ko|ne))?)"
VOL = r"(?:(?:awaaz|awaz|avaaz|avaj|awaj|aawaz|aavaj|volume|sound)(?:\s+(?:ko|ne))?)"
PC = r"(?:(?:mera|meri|maru|apna|ye|yeh|pura)\s+)?(?:computer|pc|laptop|system)(?:\s+(?:ko|ne))?"
SITES = r"(?:youtube|yt|google|spotify|amazon|flipkart|gmail|github|wikipedia|netflix|bing|maps)"
_APPS = re.compile(r"(?:chrome|brave|edge|firefox|browser|notepad|calculator|camera|whatsapp|telegram|spotify|youtube|gmail|settings?|word|excel|powerpoint|"
                   r"vs\s?code|code|terminal|explorer|paint|discord|slack|teams|zoom|capcut|vlc|instagram|facebook|cursor|obsidian)", re.I)  # "Chrome chalao" is open, "Kesariya chalao" is play

# Said in a question, a story or a refusal, never in an order this grammar takes: with one of these left in a name, it is no command
_NOT = re.compile(r"\b(?:hai|hain|ho|hu|hoon|hun|tha|thi|the|thay|chhe|che|kya|kyun|kyu|kyon|kyo|kaise|kaisa|kaisi|kaun|kon|kab|kahan|kaha|kisne|kisko|kitn[aei]|"
                  r"nahi|nahin|nai|nathi|mat|na|ne|maine|usne|tune|tumne|humne|main|mai|hum|woh|wo|vo|gaya|gayi|gaye|raha|rahi|rahe|diya|diye|liya|bola|bolo|kaha|"
                  r"agar|lekin|kyunki|toh|to|sakta|sakte|sakti|chahiye|pasand|shu|su|kem|karke|karta|karte|the|and|is|are|do|don't|open|close|translate|mean|means|"
                  r"what|how|why|say|said|tell|write|about)\b", re.I)
_LEAD = re.compile(r"^(?:(?:are|arre|arey|oye|suno|sun|hey|ok|okay|acha|accha|achha|chal|chalo|monday|please|pls|plz|zara|jara|bhai|yaar|dost|abhi|jaldi(?:\s+se)?|ek\s+baar|"
                   r"mujhe|mane|mere\s+liye|mara\s+mate|haan|ha|ab|have)[\s,]+)+", re.I)
_TAIL = re.compile(r"(?:[\s,]+(?:na|ne|ji|please|pls|plz|yaar|bhai|zara|jara|abhi|jaldi(?:\s+se)?|dost|monday|ab|have|mere\s+liye))+$", re.I)
_AND = re.compile(r"\s+(?:aur(?:\s+(?:phir|fir))?|phir|fir|ane(?:\s+pachh?i)?|and(?:\s+then)?|then)\s+", re.I)

_NUM = {w: n for n, ws in enumerate(("", "ek", "do be", "teen tin tran", "char chaar", "paanch panch", "chhe chhah chha che chah", "saat sat", "aath ath", "nau nav no",
                                     "das dus", "gyarah gyara agiyar", "barah bara baar"), 0) for w in ws.split()}
_NUM.update({"pandrah": 15, "pandra": 15, "bees": 20, "vis": 20, "pachees": 25, "tees": 30, "tis": 30, "chalis": 40, "pachas": 50})
_N = r"(?:\d{1,3}|" + "|".join(sorted(_NUM, key=len, reverse=True)) + ")"
_UNIT = r"(?P<unit>minute?s?|minat|min|ghante|ghanta|ghanto|kalak|hours?|seconds?|sekand)(?:_ma)?"
_LATER = r"(?:ke\s+baad|baad|bad|mein|me|ma|pachh?i|_ma)"
DUR = re.compile(rf"\b(?:(?P<half>aadh[ae]|adadh[aoi]|half)|(?P<x>dedh|dodh|dhai|adhi)|(?P<h>saadhe|sadhe|sada)\s+(?P<hn>{_N})|(?P<n>{_N}))\s+{_UNIT}\b", re.I)
_DAYS = {"somvar": "Monday", "mangalvar": "Tuesday", "budhvar": "Wednesday", "guruvar": "Thursday", "shukravar": "Friday", "shanivar": "Saturday", "ravivar": "Sunday",
         "somwar": "Monday", "mangalwar": "Tuesday", "budhwar": "Wednesday", "guruwar": "Thursday", "shukrawar": "Friday", "shaniwar": "Saturday", "raviwar": "Sunday", "itwar": "Sunday", "weekend": "Saturday"}
_PART = {"subah": "am", "subha": "am", "savere": "am", "savare": "am", "sawere": "am", "dopahar": "noon", "dopehar": "noon", "bapore": "noon", "shaam": "pm", "sham": "pm", "saanje": "pm", "sanje": "pm",
         "raat": "night", "rat": "night", "ratre": "night", "rate": "night"}
_PART_ALONE = {"am": "morning", "noon": "afternoon", "pm": "evening", "night": "night"}
_KO = r"(?:\s+(?:ko|ke|ka|ki|mein|me|ne|na|pe|par)\b)?"
WHEN = re.compile(rf"\b(?:(?P<every>(?:har|dar)\s+(?:haft[ea]\s+(?:k[aei]\s+)?)?(?:roz|din|weekday|working\s+day|{'|'.join(_DAYS)})|som[vw]ar\s+se\s+shukra[vw]ar(?:\s+tak)?|har\s?roz|roz(?:ana)?|daily|dar\s?roj|roj)\b{_KO}\s*)?"
                  rf"(?:(?P<day>agle\s+hafte|kal|kale|aaj|aaje|parso|parson|parmdivse|{'|'.join(_DAYS)})\b{_KO}\s*)?"
                  rf"(?:(?P<part>{'|'.join(_PART)})\b{_KO}\s*)?"
                  rf"(?:(?:(?P<frac>saadhe|sadhe|sada|sawa|sava|paune|pona|pone)\s+)?(?P<clock>\d{{1,2}}(?:[:.]\d{{2}})?|dedh|dhai|{_N})\s*(?:baje|bje|vagye|vage|vagya|vaage){_KO})?", re.I)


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
    c = m["clock"]
    if not c:
        return None
    h, mi = (1, 30) if c == "dedh" else (2, 30) if c == "dhai" else map(int, re.split(r"[:.]", c)) if re.search(r"[:.]", c) else (int(c) if c.isdigit() else _NUM[c], 0)
    f = (m["frac"] or "")[:2]
    h, mi = (h, 30) if f == "sa" and m["frac"][:3] in ("saa", "sad") else (h, 15) if f == "sa" else (h - 1 or 12, 45) if f == "pa" or f == "po" else (h, mi)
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
        said = [{"kal": "tomorrow", "kale": "tomorrow", "aaj": "today", "aaje": "today"}.get(day) or ("next week" if day.startswith("agle") else "") or (f"on {_DAYS[day]}" if day in _DAYS else "")]
    if every:
        d = "weekend" if "weekend" in every else "weekday" if re.search(r"weekday|working| se ", every) else next((v for k, v in _DAYS.items() if k in every), None)
        said = [f"every {d or 'day'}"]
    if clock:
        said.append(clock)
    elif part:
        said = ["tonight" if part == "night" else f"this {_PART_ALONE[part]}"] if said[0] in ("today", "") else [said[0], _PART_ALONE[part]]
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
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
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
    several = len(parts) > 1 and all(parts) and not any(p.startswith(("remind", "stop", "what")) for p in parts)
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

    # what is on, and the short ones
    if m(rf"(?:(?:sab\s+)?band\s+{DO}|bandh\s+{DO}|ruko|ruk\s*(?:jao|ja)|roko|rok{AUX}|bas(?:\s+(?:{DO}))|raho?\s+do|rehne\s+do|raheva\s+do|stop\s+{DO}|cancel\s+{DO})"):
        return "stop"
    if m(r"chup(?:\s+(?:ho\s*ja(?:o)?|raho|kar\s*o?))?"):
        return "be quiet"
    if x := m(r"(?:abhi\s+)?(?P<x>[a-z]{2,}(?:\s+[a-z]+){0,2})\s+(?:mein|me|ma|_ma)\s+(?:abhi\s+)?(?:kitne\s+baje\s+(?:hai|hain|he)|(?:time|samay)\s+kya\s+(?:hua\s+)?hai|kya\s+time\s+(?:hua\s+)?hai|ketla\s+vagya(?:\s+chhe|\s+che)?)"):
        return f"what time is it in {x['x']}"  # (a place the time zones don't know isn't exact: router.route leaves it to Jev)
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<d>aaj|aaje|kal|kale)\s+(?:(?:maine|humne|me|ame)\s+)?(?:kya(?:\s+kya)?(?:\s+kaam)?\s+ki(?:ya|ye)|shu(?:\s+shu)?\s+karyu)(?:\s+(?:hai|tha|hatu))?"):
        return f"what did I do {'today' if x['d'].lower().startswith('aaj') else 'yesterday'}"
    if m(r"(?:mera\s+|mari\s+|maru\s+)?mic(?:rophone)?\s+(?:chal\s+raha|(?:theek\s+se\s+)?kaam\s+kar\s+raha|chalu)\s+(?:hai|he)(?:\s+kya)?"):
        return "is my mic working"
    if m(r"(?:mera\s+|meri\s+|maru\s+)?(?:last|aakhri|akhri|chhell[ou]|pichhl[ai])\s+note\s+(?:padho|padh\s*do|sunao|suna\s*do|dikhao|dikha\s*do|vancho|batao|batavo)"):
        return "read my last note"
    if m(r"(?:mera\s+|meri\s+|maru\s+)?(?:last|aakhri|akhri|chhell[ou])\s+download\s+(?:kahan|kaha|kya)\s+(?:hai|he|chhe|che|gaya)"):
        return "where is my last download"
    if x := m(rf"(?:(?:mera|meri|maru|mari)\s+)?(?P<x>wi-?\s?fi|bluetooth)(?:\s+(?:ko|ne))?\s+(?:(?P<on>{START})|(?:band|bandh|off)\s+{DO})"):
        return f"turn {'on' if x['on'] else 'off'} {'bluetooth' if x['x'].lower() == 'bluetooth' else 'wifi'}"
    if m(rf"(?:mera\s+|meri\s+|maru\s+)?(?:last|aakhri|akhri|chhell[ou])\s+download\s+(?:ko\s+)?(?:delete\s+{DO}|hatao|hata\s*do|mita\s*do)"):
        return "delete my last download"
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
    if x := m(r"(?P<d>\d{1,2}\s+[a-z]+(?:\s+\d{4})?|christmas|new\s+year|independence\s+day|republic\s+day)\s+(?:ko\s+|ka\s+|na\s+|ne\s+)?(?:kaun\s?sa|konsa|kayo|kyo)\s+(?:din|vaar|var|divas)\s+(?:hai|he|hoga|chhe|che|hase)"):
        return f"what day is {x['d'].lower()}"
    if x := m(r"(?P<d>\d{1,2}\s+[a-z]+(?:\s+\d{4})?|christmas|new\s+year|independence\s+day|republic\s+day)\s+(?:mein|me|ko|ma|ke\s+liye|tak)\s+(?:kitne|ketla)\s+(?:din|divas)\s+(?:baaki|baki|bache|bacha)(?:\s+(?:hai|hain|he|chhe|che))?"):
        return f"how many days until {x['d'].lower()}"
    if m(rf"full\s?screen\s+(?:mein\s+|me\s+)?(?:{DO}|dikhao)"):
        return "go full screen"
    if m(rf"(?:(?:mera|meri|maru|mari)\s+)?clipboard\s+(?:ko\s+|ne\s+)?(?:khali|khaali|saaf|saf|empty|clear)\s+{DO}"):
        return "clear my clipboard"
    if m(r"(?:abhi\s+)?(?:kitne\s+baje\s+(?:hai|hain|he)|kitna\s+baj[ae]?\s+(?:hai|raha\s+hai)|kitne\s+baj\s+(?:rahe\s+hain?|gaye)|(?:time|samay)\s+(?:kya|kitna)\s+(?:hua|ho\s+raha|ho\s+gaya)(?:\s+hai)?|"
         r"(?:time|samay)\s+(?:kya|kitna)\s+hai|kya\s+time\s+(?:hua|ho\s+raha|hai)(?:\s+hai)?|time\s+batao|samay\s+batao|ketla\s+vagya(?:\s+chhe|\s+che)?|time\s+shu\s+thayo)"):
        return "what time is it"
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
    if m(rf"{VOL}\s+{UP}"):
        return "volume up"
    if m(rf"{VOL}\s+{DOWN}"):
        return "volume down"
    if x := m(rf"stop\s?watch\s+(?:(?P<on>{START}|{RUN})|{STOP}|{CLOSE})"):
        return "start a stopwatch" if x["on"] else "stop the stopwatch"
    if m(r"(?:ek\s+)?(?:sikka|coin)\s+(?:uchh?al(?:o|na|\s*do)|uchhalo|flip\s+karo|toss\s+karo)"):
        return "flip a coin"
    if m(rf"(?:is|aa|yeh?)\s+window\s+(?:ka|ki|no|nu)\s+(?:ek\s+)?screenshot\s+{TAKE}"):
        return "take a screenshot of this window"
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
    if x := m(rf"(?:(?P<w>{MUSIC}|video)\s+)?(?:wapas|vapas|fir\s?se|phir\s?se|dobara|pachhu|resume)\s+(?:{PLAY}|{RUN}|{START}|{DO})"):
        return f"resume the {'video' if (x['w'] or '').lower() == 'video' else 'music'}"
    if m(rf"{MUSIC}\s+(?:{PLAY}|{RUN}|{HEAR}|{START})"):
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
    if x := m(rf"(?:mer[ae]\s+)?(?:sab\s+)?(?P<k>timer|alarm|reminder)s?\s+(?:{CLOSE}|{STOP}|cancel\s+{DO})"):
        return f"cancel the {x['k'].lower()}"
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
        if x["app"] and not app or re.search(r"\b(?:kya|kisne|mat|nahi|nahin|code|email|mail|essay|story|kahani|kavita|poem|letter|message)\b", x["x"], re.I):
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


def asks(text):
    """A question in Hindi, Hinglish or Gujarati (to be answered out loud): it has a question word that no order has."""
    return any(w.lower() in {"kya", "kyun", "kyu", "kyon", "kaise", "kaisa", "kaisi", "kaun", "kab", "kahan", "kitna", "kitne", "kitni", "shu", "kem", "ketla", "kyare"} for w in roman(text))


if __name__ == "__main__":  # python -m core.hinglish
    from core import router
    PAIRS = [
     ("Chrome kholo", "open Chrome"), ("Chrome khol do", "open Chrome"), ("zara Notepad kholna", "open Notepad"), ("Monday, WhatsApp kholo", "open WhatsApp"),
     ("Downloads folder kholo", "open Downloads folder"), ("mera downloads folder kholo", "open my downloads folder"), ("YouTube chalu karo", "open YouTube"), ("Chrome chalao", "open Chrome"),
     ("Chrome open karo", "open Chrome"), ("kholo Chrome", "open Chrome"), ("Chrome ko kholo na please", "open Chrome"), ("VS Code khol dena", "open VS Code"),
     ("Chrome band karo", "close Chrome"), ("Spotify band kar do", "close Spotify"), ("band karo Chrome", "close Chrome"), ("Notepad close karo", "close Notepad"), ("Chrome hata do", "close Chrome"), ("YouTube band karo", "close YouTube"), ("downloads folder band karo", "close downloads folder"),
     ("gaana bajao", "play music"), ("music chalao", "play music"), ("koi accha gaana lagao", "play music"), ("Arijit Singh ke gaane bajao", "play Arijit Singh songs"),
     ("Kesariya bajao", "play Kesariya"), ("Kesariya wala gaana lagao", "play Kesariya"),
     ("YouTube pe lofi chalao", "play lofi on YouTube"), ("youtube par lofi music laga do", "play lofi on youtube"), ("Spotify par Kesariya bajao", "play Kesariya on Spotify"),
     ("gaana band karo", "pause the music"), ("gaana roko", "pause the music"), ("music pause karo", "pause the music"), ("video rok do", "pause the video"),
     ("gaana wapas chalao", "resume the music"), ("agla gaana", "next song"), ("agla gaana lagao", "next song"), ("pichla gaana lagao", "previous song"),
     ("volume kam karo", "volume down"), ("brightness kam karo", "brightness down"), ("screen ki brightness badhao", "brightness up"), ("brightness 40 karo", "set brightness to 40"), ("awaaz badhao", "volume up"), ("awaaz thodi kam karo", None), ("volume zyada karo", "volume up"), ("volume 40 karo", "set volume to 40"),
     ("volume 30 percent par kar do", "set volume to 30"), ("awaaz full karo", "set volume to 100"), ("awaaz band karo", "mute"), ("mute karo", "mute"), ("awaaz chalu karo", "unmute"),
     ("band karo", "stop"), ("ruko", "stop"), ("bas karo", "stop"), ("chup ho jao", "be quiet"),
     ("screenshot lo", "take a screenshot"), ("screenshot le lo", "take a screenshot"), ("ek screenshot lelo", "take a screenshot"),
     ("recycle bin khali karo", "empty the recycle bin"), ("recycle bin saaf kar do", "empty the recycle bin"),
     ("laptop ko sone mat do", "keep my laptop awake"), ("laptop chalu rakho", "keep my laptop awake"),
     ("light mode karo", "switch to light mode"), ("dark mode laga do", "switch to dark mode"), ("dark mode band karo", "switch to light mode"),
     ("kal subah 7 baje yaad dilana doodh lana hai", "remind me tomorrow at 7 am to doodh lana hai"),
     ("mujhe kal subah 7 baje yaad dilana ki doodh lana hai", "remind me tomorrow at 7 am to doodh lana hai"),
     ("10 minute baad yaad dilana chai", "remind me in 10 minutes to chai"), ("aadhe ghante baad yaad dilana oven band karna", "remind me in 30 minutes to oven band karna"),
     ("shaam saadhe 5 baje yaad dilana gym", "remind me at 5:30 pm to gym"), ("raat 9 baje dawai yaad dilana", "remind me at 9 pm to dawai"),
     ("doodh lana hai kal subah yaad dila dena", "remind me tomorrow morning to doodh lana hai"), ("har roz raat 10 baje dawai lene ki yaad dilana", "remind me every day at 10 pm to dawai lene"),
     ("somvar ko 9 baje meeting yaad dilana", "remind me on Monday at 9 to meeting"), ("do ghante baad phone karna yaad dilana", "remind me in 2 hours to phone karna"),
     ("10 minute ka timer lagao", "set a timer for 10 minutes"), ("dedh ghante ka timer laga do", "set a timer for 90 minutes"), ("timer lagao 5 minute ka", "set a timer for 5 minutes"),
     ("subah 6 baje ka alarm lagao", "set an alarm for 6 am"), ("kal subah 6 baje ka alarm lagao", "set an alarm for 6 am tomorrow"), ("mujhe subah 6 baje utha dena", "wake me up at 6 am"),
     ("shopping list mein doodh add karo", "add doodh to my shopping list"), ("meri shopping list dikhao", "what's on my shopping list"), ("shopping list mein kya hai", "what's on my shopping list"),
     ("shopping list me doodh aur bread daal do", "add doodh, bread to my shopping list"), ("doodh ko shopping list mein daalo", "add doodh to my shopping list"),
     ("shopping list se doodh hatao", "remove doodh from my shopping list"), ("to-do list mein bank ka kaam likho", "add bank ka kaam to my to-do list"),
     ("शॉपिंग लिस्ट में दूध डालो", "add दूध to my shopping list"), ("મારી શોપિંગ લિસ્ટ બતાવો", "what's on my shopping list"), ("શોપિંગ લિસ્ટમાં દૂધ ઉમેરો", "add દૂધ to my shopping list"),
     ("5 baje wala reminder 6 baje kar do", "move my 5 reminder to 6"), ("dawai wala reminder subah 10 baje kar do", "move my dawai reminder to 10 am"), ("mera alarm 7 baje kar do", "move my alarm to 7"),
     ("alarm 10 minute aage badha do", "move my alarm by 10 minutes"), ("reminder ko kal shaam 6 baje shift karo", "move my reminder to tomorrow at 6 pm"), ("5 વાગ્યાનું રિમાઇન્ડર 6 વાગ્યે કરી દો", "move my 5 reminder to 6"), ("5 बजे वाला रिमाइंडर 6 बजे कर दो", "move my 5 reminder to 6"), ("timer band karo", "cancel the timer"), ("alarm band karo", "cancel the alarm"), ("mere reminders dikhao", "show my reminders"),
     ("Google pe weather search karo", "search Google for weather"), ("mausam search karo", "search for mausam"), ("youtube pe python tutorial dhoondo", "search youtube for python tutorial"),
     ("Notepad mein hello likho", "type hello in Notepad"), ("hello type karo", "type hello"), ("neeche scroll karo", "scroll down"), ("upar jao", "scroll up"), ("wapas jao", "go back"),
     ("Chrome dobara kholo", "open Chrome"), ("Notepad phir se kholo", "open Notepad"), ("ક્રોમ ફરીથી ખોલો", "open Chrome"),
     ("computer lock karo", "lock my PC"), ("PC band karo", "shut down my computer"), ("computer restart karo", "restart my computer"),
     ("PC dobara chalu karo", "restart my computer"), ("पीसी दोबारा चालू करो", "restart my computer"), ("લેપટોપ બંધ કરો", "shut down my computer"),  # ("close laptop", 12-24)
     ("મારું લેપટોપ બંધ કરો", "shut down my computer"), ("લેપટોપ લોક કરો", "lock my PC"), ("લેપટોપ રીસ્ટાર્ટ કરો", "restart my computer"),
     ("london mein kitne baje hain", "what time is it in london"), ("abhi new york mein kya time hai", "what time is it in new york"), ("maine aaj kya kiya", "what did I do today"),
     ("kal maine kya kiya", "what did I do yesterday"), ("aaje me shu karyu", "what did I do today"), ("mic chal raha hai kya", "is my mic working"), ("mera mic kaam kar raha hai", "is my mic working"),
     ("mera aakhri note padho", "read my last note"), ("mera last download kahan hai", "where is my last download"), ("clipboard saaf karo", "clear my clipboard"),
     ("wifi band karo", "turn off wifi"), ("bluetooth chalu karo", "turn on bluetooth"), ("mera wifi on karo", "turn on wifi"),
     ("mera last download delete karo", "delete my last download"), ("stopwatch shuru karo", "start a stopwatch"), ("stopwatch band karo", "stop the stopwatch"), ("sikka uchhalo", "flip a coin"),
     ("is window ka screenshot lo", "take a screenshot of this window"), ("C drive kyun bhari hai", "why is my c drive full"), ("c drive mein kya bhara hai", "why is my c drive full"),
     ("disk kyun full hai", "why is my disk full"), ("chrome aur notepad side by side rakho", "put chrome and notepad side by side"), ("aakhri pdf kholo", "open the last pdf"), ("mera agla alarm kab hai", "what's my next alarm"),
     ("mera internet chal raha hai kya", "is my internet working"), ("15 august 2027 ko kaunsa din hai", "what day is 15 august 2027"), ("christmas mein kitne din baaki hai", "how many days until christmas"),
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
     ("કાલે સવારે 7 વાગ્યે યાદ કરાવજો દૂધ લેવાનું", "remind me tomorrow at 7 am to દૂધ લેવાનું"), ("ketla vagya", "what time is it"),
    ]
    NEG = ["aaj kya hai", "kal kya karna hai", "usne aaj kya kiya", "mic kahan hai",
     "do it", "do it again", "open the band page", "play the band Kaleo", "play Band Baaja Baaraat", "what do you do", "the man on the roof", "to do list", "add milk to my to do list", "lo and behold", "open Chrome",
     "close Notepad", "play lofi on YouTube", "set a timer for 10 minutes", "stop", "type hello in Notepad", "remind me at 5 to call", "make it do that", "main screen", "who is Karo", "karo", "kar do", "open karo", "kholo", "bajao",
     "kya haal hai", "kaise ho", "mujhe Chrome pasand hai", "maine Chrome kholo bola tha", "usne gaana band kar diya", "Chrome kyun nahi khul raha", "gaana kisne gaya", "translate kholo to English",
     "what does band karo mean", "type \"Chrome kholo\"", "mat kholo", "Chrome mat kholo", "Chrome band mat karo", "Chrome na kholo", "kal main bank gaya tha", "write kal subah in Notepad", "tell me about Diwali", "accha theek hai",
     "ek chutkula sunao", "wifi close karo", "wifi hatao", "bhai kya chal raha hai", "ek email likho", "essay likho", "kal yaad hai", "mujhe yaad hai kal ka match", "7 baje", "Rahul ko phone karo",
     "are Koi kam karne Tu hun aur tere phone Kaun Hai Sara photo", "next stage per manager normal Bhi Koi Manas internship Apple is K2 Install kar do negative standard deduction",
     "thoda problem hai", "Tumhare friend log Tumhara per thodi hai student Upar hai", "Sunny Shukrawar Shaniwar hai", "Aaj line match karo na", "Hai To Maine band kar rahi thi done hello", "aap batao",
     "क्या हाल है", "Ultra plan, अब 24,000. हाँ ये Ultra plan है", "Bye bye, મોકલી દેવાની છે. એ રીતે ફાઇનલ કરી દેજે", "download karo", "delete karo",
           "download band karo", "meeting band karo", "ye file hata do", "photo hatao", "order band karo", "wifi kholo"]
    for said, want in PAIRS:
        got = english(said)
        assert got == want, (said, got, want)
        if want:
            d = router.route(want, [], "deepseek_harness", "Monday", "hermes")
            assert router.exact(d), ("the rules don't take this English as an exact command", want, d["intent"], d.get("rule"))
    for said in NEG:
        assert english(said) is None, (said, english(said))
    now = datetime(2026, 12, 23, 15, 0).timestamp()
    assert english("parso shaam 6 baje bank yaad dilana", now) == "remind me on 25 December at 6 pm to bank"
    assert english("har somvar 9 baje office yaad dilana") == "remind me every Monday at 9 to office" and english("dhai ghante baad yaad dilana x") == "remind me in 150 minutes to x"
    assert english("Chrome aur Spotify band karo") == "close Chrome and Spotify" and english("tera aur mera bajao") == "play tera aur mera"
    assert asks("mausam kaisa hai") and asks("ये क्या है") and not asks("Chrome kholo") and not asks("open Chrome")
    print(f"hinglish self-check: OK ({len(PAIRS)} commands in three languages, {len(NEG)} sentences left alone)")
