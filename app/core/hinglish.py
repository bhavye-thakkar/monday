"""Hinglish, Hindi and a little Gujarati, read as the English commands the rules already know ("Chrome kholo" -> "open Chrome").

A small grammar of Monday's own, not a translator: the whole sentence has to be one command (or several joined by "aur"), its verb one nobody
says by accident; anything else is None and goes where it went before (Jev, the chat: both read Hindi themselves). router.route() keeps the
English only when it is an exact command, so this can add a command and never change an English one. What is to be typed, searched, played or
remembered stays in the owner's own words and script. Self-check: python -m core.hinglish
"""
import re
from datetime import datetime, timedelta

from . import places

# Python keeps 512 compiled patterns and throws the oldest away; the rules here, in router and in remind have over 2,800. So up to 61 were built anew for one sentence (131 ms, now 18),
# and 36,580 in the router's own check (2,861 now), which ran into its 60 s (2027-01-01). No more memory used. The second number is re's quick store in front of that one (256): english() takes 1.2 ms instead of 1.8.
# ponytail: re's own private numbers; where a later Python has none, this line does nothing.
re._MAXCACHE, re._MAXCACHE2 = 4096, 2048

# Devanagari and Gujarati words -> how the grammar below spells them. Whole words only; any other word stays as it is (a song, a name).
SCRIPT = dict(p.split("=") for p in """
बहन=behen बहेन=behen पत्नी=patni बीवी=biwi पति=pati माँ=maa मां=maa पापा=papa जन्मदिन=janamdin बर्थडे=birthday एलर्जी=allergy भूल=bhool कब=kab जनवरी=january फरवरी=february मार्च=march अप्रैल=april मई=may जून=june जुलाई=july अगस्त=august सितंबर=september अक्टूबर=october नवंबर=november दिसंबर=december
બહેન=ben બહેનનો=ben_no બહેનનું=ben_nu ભાઈ=bhai ભાઈનો=bhai_no ભાઈનું=bhai_nu પત્ની=patni પત્નીનો=patni_no પત્નીનું=patni_nu જન્મદિવસ=janamdivas બર્થડે=birthday એલર્જી=allergy ભૂલી=bhooli જાન્યુઆરી=january ફેબ્રુઆરી=february માર્ચ=march માર્ચે=march એપ્રિલ=april એપ્રિલે=april જૂન=june જુલાઈ=july ઓગસ્ટ=august સપ્ટેમ્બર=september ઓક્ટોબર=october નવેમ્બર=november ડિસેમ્બર=december
तुम=tum सकते=sakte सकती=sakti તમે=tame શકો=shako કેટલા=ketla
खोलो=kholo खोल=khol खोलना=kholna खोलिए=kholiye खोलें=kholo ओपन=open बंद=band बन्द=band क्लोज=close क्लोज़=close करो=karo करना=karna कर=kar कीजिए=kijiye
कीजिये=kijiye करें=karo दो=do देना=dena दे=de दीजिए=dijiye लो=lo ले=le लेना=lena चालू=chalu शुरू=shuru स्टार्ट=start चलाओ=chalao चला=chala चलाना=chalana चलाइए=chalao बजाओ=bajao
बजा=baja बजाना=bajana बजाइए=bajao लगाओ=lagao लगा=laga लगाना=lagana सुनाओ=sunao सुना=suna दिखाओ=dikhao दिखा=dikha रोको=roko रोक=rok रुको=ruko रुक=ruk जाओ=jao बस=bas
चुप=chup हो=ho रहो=raho पॉज़=pause पॉज=pause प्ले=play कम=kam ज़्यादा=zyada ज्यादा=zyada बढ़ाओ=badhao बढाओ=badhao बढ़ा=badha घटाओ=ghatao घटा=ghata तेज़=tez तेज=tez धीमा=dheema धीमी=dheemi आवाज़=awaaz आवाज=awaaz
वॉल्यूम=volume वॉल्युम=volume म्यूट=mute अनम्यूट=unmute गाना=gaana गाने=gaane गीत=geet संगीत=music म्यूजिक=music म्यूज़िक=music अगला=agla पिछला=pichla वीडियो=video विडियो=video को=ko का=ka की=ki के=ke
कि=ki पर=par पे=pe में=mein मे=mein से=se और=aur फिर=phir मुझे=mujhe मेरा=mera प्लान=plan मेरी=meri मेरे=mere ज़रा=zara जरा=zara प्लीज=please प्लीज़=please यार=yaar भाई=bhai जी=ji ना=na अभी=abhi
तारीख=tareekh महीने=mahine रोज़ाना=rozana रोजाना=rozana प्रतिदिन=roz इतवार=itwar याद=yaad दिलाना=dilana दिला=dila दिलाओ=dilao दिलवाना=dilana कल=kal आज=aaj परसों=parso सुबह=subah सवेरे=savere दोपहर=dopahar शाम=shaam रात=raat बजे=baje बाद=baad मिनट=minute मिनिट=minute घंटे=ghante घंटा=ghanta
घण्टे=ghante सेकंड=second सेकेंड=second आधे=aadhe आधा=aadha साढ़े=saadhe साढे=saadhe सवा=sawa पौने=paune डेढ़=dedh डेढ=dedh ढाई=dhai रोज़=roz रोज=roz हर=har टाइमर=timer अलार्म=alarm रिमाइंडर=reminder
एक=ek तीन=teen चार=char पांच=paanch पाँच=paanch छह=chhe छः=chhe छे=chhe सात=saat आठ=aath नौ=nau दस=das ग्यारह=gyarah बारह=barah पंद्रह=pandrah बीस=bees तीस=tees
सोमवार=somvar मंगलवार=mangalvar बुधवार=budhvar गुरुवार=guruvar शुक्रवार=shukravar शनिवार=shanivar रविवार=ravivar
स्क्रीनशॉट=screenshot स्क्रीनशोट=screenshot स्क्रीन=screen खींचो=kheecho सर्च=search गूगल=google ढूंढो=dhoondo ढूँढो=dhoondo खोजो=khojo लिखो=likho लिख=likh टाइप=type स्क्रॉल=scroll नीचे=neeche ऊपर=upar वापस=wapas
पीछे=peeche जाओ=jao कंप्यूटर=computer कम्प्यूटर=computer लैपटॉप=laptop पीसी=PC लॉक=lock रीस्टार्ट=restart विंडो=window टैब=tab नया=naya नई=nayi छोटी=chhoti बड़ी=badi लाइट=light डार्क=dark मोड=mode
टाइम=time समय=samay क्या=kya है=hai हुआ=hua कितने=kitne बज=baj रहे=rahe हैं=hain भेजो=bhejo मत=mat नहीं=nahi क्यों=kyun कैसे=kaise कौन=kaun कब=kab कहाँ=kahan कहां=kahan
मंडे=monday मन्डे=monday मन्डें=monday
शॉपिंग=shopping लिस्ट=list ग्रोसरी=grocery डालो=daalo डाल=daal ऐड=add एड=add जोड़ो=jodo जोड़=jod हटाओ=hatao हटा=hata निकालो=nikalo निकाल=nikal
મારી=mari શોપિંગ=shopping લિસ્ટ=list લિસ્ટમાં=list_ma લિસ્ટમાંથી=list_mathi ઉમેરો=umero ઉમેરી=umeri નાખો=nakho નાખી=nakhi કાઢો=kadho બતાવો=batavo શું=shu મારે=mare કરવાનું=karvanu પ્લાન=plan આજનો=aaj_no કાલનો=kale_no છે=chhe એડ=add
क्रोम=Chrome यूट्यूब=YouTube युट्यूब=YouTube व्हाट्सएप=WhatsApp व्हाट्सऐप=WhatsApp वॉट्सऐप=WhatsApp वाट्सएप=WhatsApp नोटपैड=Notepad स्पॉटिफाई=Spotify स्पॉटीफाई=Spotify जीमेल=Gmail कैलकुलेटर=Calculator कैलक्यूलेटर=Calculator कैमरा=camera
वाईफाई=wifi वाइफाइ=wifi वाई-फाई=wifi ब्लूटूथ=bluetooth क्लिपबोर्ड=clipboard आखिरी=aakhri आख़िरी=aakhri नोट=note पढ़ो=padho पढो=padho माइक=mic साफ=saaf साफ़=saaf मैंने=maine किया=kiya વાઇફાઇ=wifi हेडफोन=headphones हेडफ़ोन=headphones स्पीकर=speaker હેડફોન=headphones વાઈફાઈ=wifi બ્લૂટૂથ=bluetooth ક્લિપબોર્ડ=clipboard સેટિંગ્સ=settings सेटिंग्स=settings सेटिंग=settings डाउनलोड्स=downloads डाउनलोड=downloads फोल्डर=folder टेलीग्राम=Telegram इंस्टाग्राम=Instagram फेसबुक=Facebook वर्ड=Word एक्सेल=Excel ब्राउज़र=browser ब्राउजर=browser
ખોલો=kholo ખોલ=khol ખોલી=kholi ખોલજો=kholjo બંધ=bandh કરો=karo કર=kar કરી=kari દો=do આપો=aapo ચાલુ=chalu વગાડો=vagado વગાડ=vagado ચલાવો=chalavo લગાવો=lagao સંભળાવો=sambhlavo ગીત=geet ગીતો=geet ગાન=geet ગાયન=geet
અવાજ=awaaz વોલ્યુમ=volume વધારો=vadharo ઓછો=ochho ઓછું=ochhu ધીમો=dhimo રોકો=roko બસ=bas આગલું=aglu આગળનું=aglu બીજું=biju પાછલું=pachhlu પર=par માં=ma ને=ne મને=mane મારું=maru મારા=mara
તારીખે=tareekh તારીખ=tareekh મહિને=mahine દર=dar દરરોજ=roj રોજ=roj અડધા=aadha અડધો=aadha પરમદિવસે=parmdivse ટાઇમર=timer અલાર્મ=alarm કલાકે=kalak મિનિટનો=minute મિનિટનું=minute કલાકનો=kalak કલાકનું=kalak મૂકો=lagao મુકો=lagao સોમવાર=somvar સોમવારે=somvar મંગળવાર=mangalvar મંગળવારે=mangalvar બુધવાર=budhvar બુધવારે=budhvar ગુરુવાર=guruvar ગુરુવારે=guruvar ગુરૂવાર=guruvar ગુરૂવારે=guruvar શુક્રવાર=shukravar શુક્રવારે=shukravar શનિવાર=shanivar શનિવારે=shanivar રવિવાર=ravivar રવિવારે=ravivar યાદ=yaad કરાવજો=karavjo અપાવજો=apavjo દેવડાવજો=devdavjo કાલે=kale આજે=aaje સવારે=savare બપોરે=bapore સાંજે=saanje રાત્રે=ratre રાતે=ratre વાગ્યે=vagye વાગે=vagye મિનિટ=minute મિનિટમાં=minute_ma કલાક=kalak કલાકમાં=kalak_ma પછી=pachhi અડધો=adadho
સાડા=saadhe વાગ્યાનું=vagyanu વાગ્યાનો=vagyanu વાગ્યાની=vagyanu રિમાઇન્ડર=reminder રિમાઈન્ડર=reminder રિમાઇન્ડરને=reminder વાળું=vala વાળો=vala વાળી=vala वाला=wala वाली=wala वाले=wala સવા=sawa પોણા=paune એક=ek બે=be ત્રણ=tran ચાર=char પાંચ=paanch છ=chha સાત=saat આઠ=aath નવ=nav દસ=das અગિયાર=agiyar બાર=baar
સ્ક્રીનશોટ=screenshot લો=lo લઈ=lai પાડો=pado લખો=lakho શોધો=shodho સર્ચ=search ગૂગલ=google નીચે=neeche ઉપર=upar જાઓ=jao કમ્પ્યુટર=computer કોમ્પ્યુટર=computer લેપટોપ=laptop લૅપટૉપ=laptop પીસી=PC રીસ્ટાર્ટ=restart ફરી=phir ફરીથી=dobara દોબારા=dobara दोबारा=dobara दुबारा=dobara લોક=lock લાઇટ=light ડાર્ક=dark મોડ=mode અને=ane નહીં=nahi ના=na
ક્રોમ=Chrome યુટ્યુબ=YouTube યૂટ્યૂબ=YouTube વોટ્સએપ=WhatsApp વોટ્સએપ=WhatsApp નોટપેડ=Notepad સ્પોટીફાય=Spotify મંડે=monday મન્ડે=monday ટાઈમર=timer એલાર્મ=alarm
फोटो=photo फ़ोटो=photo तस्वीर=photo अगली=agli पिछली=pichli स्लाइड=slide स्लाइडशो=slideshow वॉलपेपर=wallpaper वालपेपर=wallpaper बदलो=badlo कविता=kavita कहानी=kahani निबंध=nibandh शुरु=shuru ईमेल=email बॉस=boss पत्र=patra
છેલ્લો=chhello છેલ્લી=chhelli છેલ્લું=chhellu ફોટો=photo ફોટા=photos સ્લાઇડ=slide આગળની=agli પાછળની=pichli વોલપેપર=wallpaper બદલો=badlo કઈ=kai નોટપેડમાં=notepad_ma કવિતા=kavita વાર્તા=varta નિબંધ=nibandh મારો=maro સેટિંગ=settings
फोन=phone फ़ोन=phone मोबाइल=mobile भेज=bhej पीडीएफ=pdf ફોન=phone મોબાઇલ=mobile ડાઉનલોડ=download મોકલો=moklo મોકલ=mokl મોકલી=mokli પીડીએફ=pdf
बारिश=barish बारीश=barish होगी=hogi आएगी=aayegi पड़ेगी=padegi मौसम=mausam कैसा=kaisa गर्मी=garmi ठंड=thand ठंडी=thandi बाहर=bahar रही=rahi रहा=raha रहेगा=rahega होगा=hoga वेदर=weather વરસાદ=varsad પડશે=padshe આવશે=avshe હવામાન=havaman કેવું=kevu ગરમી=garmi બહાર=bahar
पिछले=pichle हफ्ते=hafte हफ़्ते=hafte हफ्ता=hafta हफ़्ता=hafta प्रिंट=print प्रिन्ट=print यह=yeh ये=ye इसको=isko इसे=ise दिवाली=diwali होली=holi कितनी=kitni ગયા=gaya ગઈ=gai અઠવાડિયાના=athvadiya_na અઠવાડિયાની=athvadiya_na મહિનાના=mahina_na મહિનાની=mahina_na ગઈકાલના=gaikal_na ગઈકાલની=gaikal_na આજના=aaj_na આજની=aaj_na પ્રિન્ટ=print પ્રિંટ=print દિવાળી=diwali દિવાળીના=diwali_na આને=aane આ=aa ફાઇલ=file ફાઈલ=file फाइल=file फ़ाइल=file
इस=is इन=in लास्ट=last आखरी=aakhri डिलीट=delete कॉपी=copy पेस्ट=paste बैटरी=battery बैट्री=battery पेज=page नाम=naam जो=jo वो=wo वह=wo डॉक्यूमेंट=document सब=sab थोड़ा=thoda थोडा=thoda थोड़ी=thodi थोडी=thodi फुल=full बना=bana बनाओ=banao
स्लो=slow टेक्स्ट=text दिन=din ऑन=on ऑफ=off सेव=save साइड=side ब्राइटनेस=brightness लिंक=link ट्रांसलेट=translate कितना=kitna इतना=itna इतनी=itni नए=naye नये=naye टैब्स=tabs बाकी=baaki न्यूज़=news न्यूज=news समाचार=samachar खबर=khabar खबरें=khabaren
मेल=mail चेक=check तक=tak चल=chal साइज=size साइज़=size ज़िप=zip जिप=zip इंटरनेट=internet नेट=net दबाओ=dabao सेलेक्ट=select आगे=aage कुछ=kuch सारे=saare सारी=saari सबसे=sabse बहुत=bahut बोलो=bolo था=tha थी=thi प्रतिशत=percent परसेंट=percent रखो=rakho
छोटा=chhota नोटिफिकेशन=notifications नोटिफिकेशंस=notifications डेस्कटॉप=desktop हुई=hui ऐप=app एप=app ड्राइव=drive समरी=summary ब्रेव=Brave छुपाओ=chhupao छिपाओ=chhupao स्पीड=speed नाइट=night तुमने=tumne खाली=khali कनेक्ट=connect काम=kaam हाइबरनेट=hibernate
इससे=isse यहाँ=yahan यहां=yahan लिखा=likha नोट्स=notes जगह=jagah जल्दी=jaldi डॉलर=dollar यूरो=euro पाउंड=pound रेट=rate भाव=bhav रुपये=rupaye रुपए=rupaye बताओ=batao बता=bata बताइए=bataiye बताइये=bataiye बताना=batana कहो=kaho आर्टिकल=article
वेबसाइट=website शटडाउन=shutdown कैंसिल=cancel एंटीवायरस=antivirus फायरवॉल=firewall लिए=liye बचा=bacha बची=bachi पहले=pehle पासवर्ड=password डिस्क=disk गरम=garam गर्म=garam खत्म=khatam ख़त्म=khatam देर=der चलेगी=chalegi किसने=kisne समझाओ=samjhao
हिंदी=hindi हिन्दी=hindi गुजराती=gujarati अंग्रेजी=english अंग्रेज़ी=english इंग्लिश=english मिनिमाइज=minimize मिनिमाइज़=minimize
બેટરી=battery કહો=kaho કહેજો=kahejo બતાવજો=batavjo મોસમ=mausam ડોલર=dollar યુરો=euro પાઉન્ડ=pound ભાવ=bhav રેટ=rate નો=no ની=ni નું=nu નુ=nu કેટલી=ketli કેટલો=ketlo બાકી=baki સમાચાર=samachar ન્યૂઝ=news ન્યુઝ=news સમય=samay ટાઇમ=time ટાઈમ=time
વાગ્યા=vagya મેલ=mail ઈમેલ=email ચેક=check શટડાઉન=shutdown બ્રાઇટનેસ=brightness ઇન્ટરનેટ=internet ઈન્ટરનેટ=internet નેટ=net ચાલે=chale ડિલીટ=delete કોપી=copy પેસ્ટ=paste પેજ=page લિંક=link સેવ=save બનાવો=banavo કેમ=kem જલ્દી=jaldi
ઉતરી=utri જાય=jay નામ=naam ગુજરાતી=gujarati હિન્દી=hindi અંગ્રેજી=english સમજાવો=samjhao એપ=app ડ્રાઇવ=drive
सूर्यास्त=suryast सूर्योदय=suryoday सूरज=suraj डूबेगा=dubega ढलेगा=dhalega निकलेगा=nikalega उगेगा=ugega छुट्टी=chutti रैम=ram मेमोरी=memory बड़ा=bada बड़ी=badi बडा=bada छोटी=chhoti सा=sa सी=si पुरानी=purani खोला=khola खोली=kholi फोल्डर=folder फ़ोल्डर=folder वीडियो=video
સૂર્યાસ્ત=suryast સૂર્યોદય=suryoday સૂરજ=suraj ક્યારે=kyare આવતીકાલે=aavtikale રજા=raja રેમ=ram મેમરી=memory મોટો=moto મોટી=moti મોટું=motu સૌથી=sauthi કયો=kayo કયું=kayu ફોલ્ડર=folder વિડિયો=video વીડિયો=video ખોલ્યું=kholyu જૂની=juni
पास=paas लंबी=lambi लम्बी=lambi लंबा=lamba लम्बा=lamba पुराना=purana स्टोरेज=storage
रिसर्च=research રિસર્ચ=research गई=gai ગયું=gayu થઈ=thai વાગ્યું=vagyu मिस=miss મિસ=miss पच्चीस=25 पचीस=25 चालीस=40 पचास=50 साठ=60 सत्तर=70 अस्सी=80 नब्बे=90 सौ=100 પચ્ચીસ=25 ત્રીસ=30 ચાલીસ=40 પચાસ=50 સાઠ=60 સિત્તેર=70 એંસી=80 નેવું=90 વીસ=20
માઈક=mic માઇક=mic સ્પીકર=speaker ઈન્ટરનેટ=internet ઇન્ટરનેટ=internet પીસીમાં=pc_ma લેપટોપમાં=laptop_ma જગ્યા=jagya મેં=me કર્યું=karyu પાસે=pase આવાજ=awaaj જૂનો=juno લાંબો=lambo લાંબી=lambi નોટ્સ=notes
सुन=sun आ=aa सुनाई=sunai तुम्हें=tumhe तुझे=tujhe आपको=aapko છો=chho આવે=aave સાંભળો=sambhlo સાંભળે=sambhle સંભળાય=sambhlay તમને=tamne તું=tu તુ=tu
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
LIT = rf"(?:(?:{BIT}\s+)?(?:(?:screen\s+(?:ki|ni)\s+)?(?:brightness|roshni)|screen\s+(?:ki|ni|no|nu)\s+(?:light|prakash))(?:\s+(?:ko|ne))?(?:\s+{BIT})?)"  # ("light" alone is the room's)
VOL = rf"(?:(?:{BIT}\s+)?(?:(?:gaan[ae]|gan[ae]|gito|song|music|video|speakers?|head\s?phones?)\s+(?:ki|ka|ni|no|nu)\s+)?(?:awaaz|awaz|avaaz|avaj|avaaj|awaj|aawaz|aavaj|volume|sound)(?:\s+(?:ko|ne))?(?:\s+{BIT})?)"
PC = r"(?:(?:my|mera|meri|mere|maru|mara|maara|maro|apna|ye|yeh|pura)\s+)?(?:computer|pc|laptop|system)(?:\s+(?:ko|ne))?"
SITES = r"(?:youtube|yt|google|spotify|amazon|flipkart|gmail|github|wikipedia|netflix|bing|maps)"
_BROWSER = r"(?:google\s+chrome|chrome|brave|edge|firefox|opera)"
_KEYS = r"(?:enter|escape|esc|tab|space(?:\s?bar)?|backspace|delete|page\s+(?:up|down)|(?:up|down|left|right)\s+arrow)"
PRESS = rf"(?:dabao|daba{AUX}|dabaao|dabavo|dabavi\s+(?:do|aapo)|press\s+{DO})"
_APPS = re.compile(r"(?:chrome|brave|edge|firefox|browser|notepad|calculator|camera|whatsapp|telegram|spotify|youtube|gmail|settings?|word|excel|powerpoint|"
                   r"vs\s?code|code|terminal|explorer|paint|discord|slack|teams|zoom|capcut|vlc|instagram|facebook|cursor|obsidian)", re.I)  # "Chrome chalao" is open, "Kesariya chalao" is play

# Said in a question, a story or a refusal, never in an order this grammar takes: with one of these left in a name, it is no command
_NOT = re.compile(r"\b(?:hai|hain|ho|hu|hoon|hun|tha|thi|the|thay|chhe|che|kya|kyun|kyu|kyon|kyo|kaise|kaisa|kaisi|kaun|kon|kab|kahan|kaha|kisne|kisko|kitn[aei]|"
                  r"nahi|nahin|nai|nathi|mat|na|ne|maine|usne|tune|tumne|humne|main|mai|hum|woh|wo|vo|gaya|gayi|gaye|raha|rahi|rahe|diya|diye|liya|bola|bolo|kaha|"
                  r"agar|lekin|kyunki|toh|to|sakta|sakte|sakti|chahiye|pasand|shu|su|kem|karke|karta|karte|the|and|is|are|do|don't|open|close|translate|mean|means|"
                  r"what|how|why|say|said|tell|write|about)\b", re.I)
# "mere pc pe gaana band karo", as it is said from the phone (2026-12-30): the PC's name in front says where, "laptop ka volume" whose
_LEAD = re.compile(r"^(?:(?:(?:(?:mere|mera|apne|mara|is|iss)\s+)?(?:pc|laptop|computer)\s+(?:(?:pe|par|per|mein|me)(?=\s+\S+\s+\S)(?!\s+(?:kya|kaun|kon|kitn))|k[aei](?=\s+(?:volume|awaa?z|sound|brightness|screen|wi-?fi|bluetooth)\b))|(?:good\s+(?:night|morning|evening)|shubh\s+raa?tri|bye|thanks|thank\s+you|shukriya|dhanyava?a?d)(?!.*\b(?:likh\w*|type|baja\w*|vaga\w*|chala\w*|suna\w*|laga\w*|search|google|dhoondh\w*|note|message|msg|bhej\w*)\b)|are|arre|arey|oye|suno|sun|hey|ok|okay|acha|accha|achha|chal|chalo|monday|please|pls|plz|zara|jara|bhai|yaar|dost|abhi|jaldi(?:\s+se)?|ek\s+baar|"
                   r"mujhe|mane|mere\s+liye|mara\s+mate|haan|ha|ab|have)[\s,]+)+", re.I)
_TAIL = re.compile(r"(?:[\s,]+(?:na|ne|ji|please|pls|plz|yaar|bhai|zara|jara|abhi|jaldi(?:\s+se)?|dost|monday|ab|have|mere\s+liye))+$", re.I)
_AND = re.compile(r"\s+(?:aur(?:\s+(?:phir|fir))?|phir|fir|ane(?:\s+pachh?i)?|and(?:\s+then)?|then)\s+", re.I)

_NUM = {w: n for n, ws in enumerate(("", "ek", "do be", "teen tin tran", "char chaar", "paanch panch", "chhe chhah chha che chah", "saat sat", "aath ath", "nau nav no",
                                     "das dus", "gyarah gyara agiyar", "barah bara baar"), 0) for w in ws.split()}
_NUM.update({"pandrah": 15, "pandra": 15, "bees": 20, "vis": 20, "pachees": 25, "tees": 30, "tis": 30, "chalis": 40, "pachas": 50})
_LEVELS = {**_NUM, "saath": 60, "sath": 60, "sattar": 70, "sitter": 70, "assi": 80, "ensi": 80, "nabbe": 90, "nevu": 90, "sau": 100, "aadha": 50, "half": 50, "full": 100}  # ("volume pachas karo"; "saath" is also "with": only here)
_LEVEL = r"(?:\d{1,3}|" + "|".join(sorted(_LEVELS, key=len, reverse=True)) + ")"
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


# What they tell of themselves: whose, what, and words that are no name ("mera naam list mein hai", "mera naam pata hai")
_KIN = {w: en for en, ws in {"sister": "behen bahen behan bahan ben", "brother": "bhai", "wife": "biwi bivi patni", "husband": "pati", "mother": "maa ma mummy", "father": "papa pita pitaji pappa", "son": "beta dikro", "daughter": "beti dikri",
                                 "friend": "dost mitra", "colour": "rang", "food": "khana", "song": "gaana gana"}.items() for w in ws.split()}
_MINE = (r"(?P<my>mer[aei]|mar[aiou]|hamar[aei]|amar[aiou])\s+(?:(?!(?:pc|laptop|computer|phone|mobile|wi-?fi|net|files?|folders?|app|printer|router|hotspot)\b)(?P<of>[a-z']+?)(?:\s+|_)(?:k[aei]|n[aiou])\s+)?")
_WHAT = r"(?:(?P<day>birthday|bday|jana?m\s?din|jana?mdivas|(?:shaadi\s+ki\s+)?(?:anniversary|salgirah))|(?P<name>naam|name))"
_WORD = (r"(?!(?:nahi+n?|nai|nathi|mat|na|galat|sahi|khotu|kya|kyun?|kab|kaun|kaise|kaisa|kis\w*|shu|su|sha\w*|bhi|pan|aur|ane|pata|khabar|yaad|likh\w*|wahi|yahi|same|hai|mein|me|pe|par|se|ko|k[aei]|n[iou]|thi|batao|bolo|"
         r"ka(?:ha+n?|un\w*)|ko(?:u|)n\s?s[aei]|kidhar|kyaa?n|ket\w+|kitn\w+|aa(?:ta|ti|te)?|ja(?:ta|ti|te)|ho(?:ta|ti|te)?|kar(?:ta|ti|te)?|lag(?:ta|ti|te)|chal(?:ta|ti|te)?|baj(?:ta|ti)|re?h(?:ta|ti|te)|rah[aei]|ga[iy][aei]?|chuk[aei]|"
         r"bachpan|usse|isse|unse|inse|bahut|bohot|bahu|thod[aiu]|kabhi|hamesha|pehle|saal\w*|varsh\w*|mahin\w+|dino?n?|kal|aaj|subah|raat|abhi|have|kuch|sab|kaafi)\b)\S+")
_VALUE = rf"{_WORD}(?:\s+{_WORD})?"
_IS = r"(?:(?:aata|aati|hota|aave|hoy|padta)\s+)?(?:hai|he|chh?e)"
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
        if en and re.match(r"(?:what|why|how|which|when|where|who|did|is|say\s+that\s+again|read\s+my\s+last\s+note|show\s+my\s+notes)\b", en):
            return en
    if not raw or len(raw) > 240 or raw.rstrip().endswith("?") and not re.search(r"\b(?:time|baje|samay|vagya)\b|समय|टाइम|बजे|વાગ્યા", raw, re.I):
        return None
    words, said = raw.split(), roman(raw)
    if re.search(r"[\"“”]", raw) and not re.search(rf"{WRITE}\W*$", " ".join(said), re.I):
        return None  # (quoted words are what is spoken about, not an order; to be typed, they may be)
    cut = [i for i, w in enumerate(said) if _AND.fullmatch(f" {w} ") and not (w in ("phir", "fir") and said[i + 1:i + 2] == ["se"])]  # ("phir se" is "again")
    parts, at = [], 0
    for i in [*cut, len(said)]:
        if i > at:
            bare = parts and parts[-1] and re.fullmatch(rf"(?:(?:isko|ise|wo|woh)\s+)?{OPEN}", " ".join(said[at:i]), re.I)
            parts.append("open it" if bare else _one(words[at:i], said[at:i], now))  # ("folder banao aur kholo" opened a program called “folder banao aur”, 2027-01-01)
        at = i + 1
    several = len(parts) > 1 and all(parts) and not any(p.startswith(("remind", "stop", "what")) and p != "what time is it" for p in parts)
    return " and ".join(parts) if several else _one(words, said, now)  # ("tera aur mera bajao": one song's words)


TELL = rf"(?:bata(?:o|iye|vo|vjo|na|{AUX[3:-1]})|batavi\s+(?:do|aapo)|kaho|kahe(?:jo)?|kehjo)"
_TOLD = {"how much battery is left": "how much battery is left", "what time is it": "the time", "what's the weather": "the weather", "what did I download today": "what I downloaded today", "what did I do today": "what I did today"}


def _told(did, c):
    """What "… batao" / "… kaho" asks to be told, for a sentence with its time ("roz subah 8 baje battery batao" -> "how much battery is left"), or None. A question about that time ("8 baje mausam kaisa rahega") isn't one."""
    if not did or not re.search(rf"\b{TELL}\W*$", c, re.I):
        return None
    return _TOLD.get(did) or (f"the {m[1]} rate" if (m := re.fullmatch(r"what's the (\w+) rate today", did)) else None)


_KAL_WAS = re.compile(r"\bkal\w*\b.*\b(?:tha|thi|hat[iou])\b", re.I)  # "kal" is yesterday and tomorrow: with "tha" it is over
_SKY_D = {"aaj": "today", "aaje": "today", "kal": "tomorrow", "kale": "tomorrow", "parso": "the day after tomorrow", "parson": "the day after tomorrow"}
_SKY = re.compile(rf"(?:kya\s+)?(?:(?P<d>{'|'.join(_SKY_D)})\s+(?:k[ae]\s+|nu\s+)?)?(?:(?P<p>(?!(?:{'|'.join(_SKY_D)}|kya|is|mere?|aaj)\b)[a-z]+(?:\s[a-z]+)?)\s+(?:mein|me|mai|ma|ka|nu)\s+)?(?:(?P<e>{'|'.join(_SKY_D)})\s+(?:k[ae]\s+|nu\s+)?)?"
                  r"(?:(?P<rain>(?:baa?rish|varsaa?d)\s+(?:hogi|aayegi|ayegi|padegi|aa?vsh?e|padsh?e|thash?e))|(?P<now>(?:baa?rish|varsaa?d)\s+(?:(?:ho|pad)\s+rah[ai]|pade)\s+(?:hai|he|chh?e))|"
                  r"(?:mausam|havaman|weather)(?:\s+(?:kaisa|kevu|kya)(?:\s+(?:hai|he|chh?e|hoga|rahega|raheshe|hash?e))?)?(?:\s+(?:bata(?:o|iye|vo|vjo|\s+do)|kaho|kahejo))?|(?P<hot>(?:bahar\s+)?kitni\s+(?:garmi|thandi?)\s+(?:hai|he)))(?:\s+kya)?(?:\s+(?P<q>(?!(?:kya|bahar|ghar|hindi|english|angrezi|gujarati|marathi|subah|dopahar|bapore|shaam|sham|saanj|raat|raate|savare|short|detail|gaon|gaam|kamre|room|shahar|sheher|city|der|baad|celsius|fahrenheit)\b)[a-z]{3,20})\s+(?:mein|me|ma))?", re.I)


def _whose(x):
    """"my sister's birthday" of what _MINE and _WHAT caught."""
    of = (x["of"] or "").lower()
    what = "name" if x["name"] else "birthday" if re.match("b|j", x["day"], re.I) else "anniversary"
    return " ".join(filter(None, ("our" if x["my"].lower().startswith(("h", "a")) else "my", of and f"{_KIN.get(of, of)}'s", what)))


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
        if (not day or w[0].startswith("every")) and (told := _told(did, c[:w[1]] + c[w[2]:])):
            return f"{at} tell me {told}"
        if did and (not day or not re.match(r"shut|restart|put" if w[0].startswith("every") else r"shut|restart|put|play", did)) and re.match(r"(?:open|close|play|pause|mute|unmute|turn\s+(?:on|off)|lock|stop\s+the|shut\s+down\s+my|restart\s+my|put\s+the\s+PC|check\s+my\s+mail|tell\s+me\s+the\s+news|research|make\s+a\s+whiteboard)\b", did):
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

    if w and re.fullmatch(r"on \d+ [A-Z]\w+", w[0]) and (x := re.fullmatch(rf"{_MINE}{_WHAT}\s+(?:e\s+)?{_IS}", re.sub(r"\s+", " ", f"{c[:w[1]]} {c[w[2]:]}"), re.I)) and x["day"]:
        return f"{_whose(x)} is {w[0]}"  # "meri behen ka birthday 4 march ko hai"
    if x := re.fullmatch(rf"{_MINE}(?:{_WHAT}\s+(?:(?P<when>kab|kyare)\s+{_IS}|(?P<what>kya|shu|su)\s+{_IS}|(?P<forget>bh[ou]+l\s*(?:jao|ja|jaiye|jajo))|(?P<v>{_VALUE})\s+{_IS}|{_IS}\s+(?P<v2>{_VALUE}))|(?:favou?rite|pasandida|manpasand)\s+(?P<k>[a-z]+)\s+(?:(?P<whatk>kya|k(?:au|o)n\s?s[aei]|shu|su|kay[ou])|(?P<vk>{_VALUE}))\s+{_IS})", c, re.I):
        if x["k"] and not x["of"]:
            k = f"my favourite {_KIN.get(x['k'].lower(), x['k'].lower())}"
            return f"what's {k}" if x["whatk"] else f"{k} is {own(x, 'vk')}"
        if x["forget"]:
            return f"forget {_whose(x)}"
        if x["day"] and x["when"] or x["name"] and x["what"]:
            return f"{'when is' if x['day'] else 'what is'} {_whose(x)}"
        if x["name"] and (v := x["v"] and "v" or x["v2"] and "v2"):
            return f"{_whose(x)} is {own(x, v)}"
    if (x := re.fullmatch(rf"(?P<me>(?:mujhe|muje|mane)\s+)?(?:(?P<q>kis(?:\s+ch?ee?z)?|kya|shani|sheni|kai\s+vastu)(?:\s+(?:se|ki|ni|thi))?|(?P<v>{_VALUE})\s+(?:se|ki|ni|thi))\s+allergy\s+{_IS}", c, re.I)) and (x["me"] or re.search(r"\b(?:mujhe|muje|mane)\s*$", line[:a], re.I)):
        return "what am I allergic to" if x["q"] else f"I am allergic to {own(x, 'v')}"
    if sky := _SKY.fullmatch(c):  # "kal barish hogi kya", "aaj Pune ka mausam kaisa hai" (2026-12-30: a web search)
        asked = "will it rain" if sky["rain"] else "is it raining" if sky["now"] else "how hot is it" if sky["hot"] else "what's the weather"
        at = "p" if sky["p"] else "q"
        return " ".join(filter(None, (asked, f"in {own(sky, at)}" if sky[at] else "", "" if sky["now"] else _SKY_D.get((sky["d"] or sky["e"] or "").lower(), ""))))

    def name(x):
        """An app, a site or a song's words: never a piece of another sentence. "mera / meri" is "my"."""
        x = re.sub(r"^(?:ye|yeh|is|isko|isse|aa|aane)$", "this", re.sub(r"\s+(?:ko|ka|ki|ke|ne)$", "", x.strip()), flags=re.I)
        x = re.sub(r"^(?:use|usko|usse|tene|ene)$", "it", re.sub(r"^(?:mer[aei]|mar[aiu]|apn[aei])\s+", "my ", x, flags=re.I), flags=re.I)  # ("use band karo" looked for a program called “use”)
        return x if x and len(x.split()) <= 5 and not _NOT.search(x) and not re.search(r"[\"“”]", x) else None

    def m(rx):
        return re.fullmatch(rx, c, re.I)

    if (x := m(rf"(?P<x>\S.*?)\s+(?:ko\s+|se\s+|_ma\s+)?(?:connect|link)\s+{DO}") or m(r"(?:kya\s+)?(?P<is>)(?P<x>\S.*?)\s+connected\s+(?:hai|hain|he|chhe|che)(?:\s+(?:kya|kyaa))?")):  # a connector by its name (core/mcphub.py)
        from .mcphub import preset
        if e := preset(re.sub(r"^(?:mera|meri|mere|apna|maru|mari)\s+", "", x["x"], flags=re.I)):
            return f"is {e['title']} connected" if "is" in x.groupdict() else f"connect {e['title']}"
    # what today's features are called (2026-12-28): the owner's mail, the news, research, a whiteboard
    if m(r"(?:(?:(?:monday|tum|tujh|tumhare|aap|tere)\s*)?(?:mein|me|main)|(?:(?:tara|tamara|monday)\s+)?ma)\s+(?:(?:kya\s+)?nay[ai](?:\s+kya)?\s+hai|(?:shu\s+)?nav[ui](?:\s+shu)?\s+(?:che|chhe))"):
        return "what's new in you"  # (its name in front is taken for "Monday, …" and cut off: "mein naya kya hai" is what is left)
    if x := m(rf"(?:(?:mer[aei]|mar[aiou]|apn[aei])\s+)?(?:(?P<l>[a-z][\w-]*(?:\s[a-z][\w-]*)?)\s+list|(?P<a>(?:(?:ye|yeh|aa|aakhri|last)\s+)?(?:jawab|javab|answer)))\s+(?:(?P<me>mujhe|mane)|(?P<to>[\w.+-]+@[\w.-]+\w|[a-z]+)\s*(?:ko|ne|pe|par))\s+(?:e-?)?mail\s+{DO}"):
        return f"mail {'me ' if x['me'] else ''}{'my ' + x['l'] + ' list' if x['l'] else 'your answer'}{'' if x['me'] else ' to ' + x['to']}"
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
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<w>is|iss|aa|pichh?l[aei]|gay[aei]|gaya)\s+(?P<d>haft[ae]|athvadiy[ae]|mahin[aeo]|saal|sal|varsh[e]?|varas)(?:\s+(?:mein|me|ma|_ma))?\s+(?:(?:maine|humne|me|ame)\s+)?(?:kya(?:\s+kya)?(?:\s+kaam)?\s+ki(?:ya|ye)|shu(?:\s+shu)?\s+karyu)(?:\s+(?:hai|tha|hatu))?"):
        w = x["d"].lower()
        return f"what did I do {'this' if x['w'].lower() in ('is', 'iss', 'aa') else 'last'} {'week' if w[0] in 'ha' else 'month' if w[0] == 'm' else 'year'}"
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<d>aaj|aaje|kal|kale)\s+(?:(?:maine|humne|me|ame)\s+)?(?:kya(?:\s+kya)?(?:\s+kaam)?\s+ki(?:ya|ye)|shu(?:\s+shu)?\s+karyu)(?:\s+(?:hai|tha|hatu))?"):
        return f"what did I do {'today' if x['d'].lower().startswith('aaj') else 'yesterday'}"
    be = r"(?:\s+(?:hai|hain|he|chh?e|tha|thi|the|hatu))?(?:\s+kya)?"  # questions about this PC and Monday itself (2026-12-31)
    if x := m(rf"(?:(?:mere|mera|mari|mara)\s+)?(?:kitne|ketla)\s+(?P<k>alarm|timer|reminder)s?(?:\s+(?:lage|lagaye|set|chalu|chal\s+rahe|mukya))?{be}"):
        return f"how many {x['k'].lower()}s do I have"
    if x := m(rf"(?P<d>aaj|kal|gaikale)\s+(?:kya(?:\s+kya)?|shu|su)\s+(?:fail\s+(?:hua|hui|thayu)|galat\s+hua){be}"):
        return f"what failed {'today' if x['d'].lower() == 'aaj' else 'yesterday'}"
    if x := m(rf"(?:maine\s+|me\s+)?(?P<d>aaj|kal|gaikale)\s+(?:maine\s+|me\s+)?(?:tumse|tujhse|aapse|tumko|tane|tamne)\s+(?:kya(?:\s+kya)?|shu|su)\s+(?:p(?:oo|u)chh?(?:a|i|yu)|bola|kaha){be}"):
        return f"what did I ask you {'today' if x['d'].lower() == 'aaj' else 'yesterday'}"
    if x := m(rf"(?:(?P<p>[a-z]{{3,20}})\s*(?:mein|me|ma|_ma)\s+)?(?:(?P<d>aaj|kal|aaje|kale|aavtikale)\s+)?(?:(?:suraj|sooraj|sun)\s+(?:kab|kyare|kitne\s+baje|ketla\s+vage)\s+(?:(?P<set>d[ou]+bega|dhalega|aathmase|aathamse)|(?:nik(?:a)?lega|ugega|ugse|uugse))|(?P<set2>suryast|sooryast|suryaast|sunset)\s+(?:kab|kyare|kitne\s+baje|ketla\s+vage)|(?:suryoday|sooryoday|sunrise)\s+(?:kab|kyare|kitne\s+baje|ketla\s+vage)){be}(?:\s+(?P<p2>[a-z]{{3,20}})\s*(?:mein|me|ma|_ma))?"):
        where = x["p"] or x["p2"]
        if _KAL_WAS.search(c):  # ("kal suryast kab tha": yesterday's)
            return None
        return f"what time is {'sunset' if x['set'] or x['set2'] else 'sunrise'} {'tomorrow' if (x['d'] or '').lower() in ('kal', 'kale', 'aavtikale') else 'today'}" + (f" in {where}" if where else "")
    if x := m(rf"(?:kya\s+)?(?P<d>aaj|kal|aaje|kale|aavtikale)\s+(?:ko\s+)?(?:(?:koi|koy|public|bank|sarkari)\s+)?(?:ki\s+|ni\s+)?(?:chh?utt[iy]+|raja|holiday){be}"):
        if _KAL_WAS.search(c):
            return None
        return f"is {'today' if x['d'].lower() in ('aaj', 'aaje') else 'tomorrow'} a holiday"
    if x := m(rf"(?:mere|mara|meri|mari)\s+(?P<f>downloads?|documents?|pictures|videos|desktop)\s*(?:mein|me|ma|_ma)?\s+(?:sabse|sauthi)\s+(?:bad[aie]|mot[iou]+)\s+folder\s+(?:kaun\s*sa|konsa|kayu|kyu){be}"):
        return f"what's the biggest folder in my {x['f'].lower()}"
    if x := m(rf"(?:(?:mera|meri|maru|mari|maro)\s+)?(?:sabse|sauthi)\s+(?:(?P<s>chh?ot[aie]|nan[iou]+)|bad[aie]|mot[iou]+)\s+(?P<k>video|photo|pdf)\s+(?:kaun\s*s[ai]|kons[ai]|kayu|kyu|kayo|kai){be}"):
        return f"what's my {'smallest' if x['s'] else 'biggest'} {x['k'].lower()}"
    if x := m(rf"(?P<x>(?!pc\b|laptop\b|computer\b|windows\b|ye\b|yeh\b|aa\b|kaun)[a-z][\w]{{2,19}})\s+(?:kitni|kitna|ketli|ketlu)\s+(?:ram|memory|raim|raima)\s+(?:le|kha|use\s+kar|vapre|lay|khay)(?:\s+rah[aio]+)?{be}"):
        return f"how much ram is {x['x'].lower()} using"
    if m(rf"(?:(?:mere|mara|is|iss|aa)\s+)?(?:pc|laptop|computer)(?:\s*(?:mein|me|ma|_ma|par|pe))?\s+(?:(?:abhi|ab)\s+)?(?:kitn[aei]|ketl[aiu]+)\s+(?:jagah|jagya|space|storage)\s+(?:bach[aei]|baa?k[iy]|khaa?li|free|left)?{be}"):
        return "how much space is left on my pc"
    if x := m(rf"(?:(?:mere|mari|mara)\s+(?:paas|pass|pas|pase)|(?:mere|mara)(?:\s+(?:pc|laptop)\s*(?:mein|me|ma|_ma))?)\s+(?:kitn[aei]|ketl[aiu]+)\s+(?P<k>photo|video|pdf|gaan[ae]|song|note)s?{be}"):
        k = x["k"].lower()
        return f"how many {'songs' if k.startswith('gaan') else k + 's'} do I have"
    if x := m(rf"(?:(?:mera|meri|maru|mari|maro)\s+)?(?:sabse|sauthi)\s+(?:(?P<o>puran[aei]|jun[aiou])|lamb[aeiou])\s+(?P<k>photo|video|pdf|gaana)\s+(?:kaun\s*s[ai]|kons[ai]|kayu|kyu|kayo|kai){be}"):
        k = {"gaana": "song"}.get(x["k"].lower(), x["k"].lower())
        return f"what's my oldest {k}" if x["o"] else f"what's my longest {k}" if k in ("video", "song") else None
    if m(rf"(?:mera|maru|mere)\s+(?:pc|laptop|computer)\s+(?:ka|nu)\s+naam\s+(?:kya|shu|su){be}"):
        return "what is my computer name"
    if m(rf"(?:mera|maru|abhi)\s+wi-?\s?fi\s+(?:kaun\s*sa|konsa|kayu|kyu){be}") or m(rf"(?:main|hum|hu|me)?\s*(?:abhi\s+)?(?:kaun\s*se|kis|konse|kaya)\s+wi-?\s?fi\s+(?:se|par|pe)\s+(?:connected|juda|jud[ae]|jodayelo)(?:\s+(?:hu|hoon|hun|chhu|chu|hai))?"):
        return "which wifi am I on"
    if m(rf"(?:(?:pc|laptop)\s+(?:ka|ki|ni|no)\s+)?(?:volume|awaa?[zj]|awaa?j)\s+(?:abhi\s+)?(?:kitn[aei]|ketl[aiou]+){be}"):
        return "what's the volume"
    if x := m(rf"(?:maine\s+|me\s+)?(?P<d>aaj|kal|gaikale|aaje)\s+(?:maine\s+|me\s+)?(?:kya(?:\s+kya)?|shu|su)\s+(?:khola|kholi|kholyu|kholyu\s+hatu|open\s+(?:kiya|karyu)){be}"):
        return f"what did I open {'today' if x['d'].lower() in ('aaj', 'aaje') else 'yesterday'}"
    if m(rf"(?:(?:mere|mara)\s+)?(?:pc|laptop|computer|windows)\s+(?:ke|ki|ni|na)?\s*(?:saath|sath|sathe)\s+(?:kaun\s*se|kaun\s*si|konse|konsi|kya\s+kya|kai|kayi)\s+apps?\s+(?:start|chalu|shuru)\s*(?:hot[eia]|thay)?{be}"):
        return "which apps start with my pc"
    if m(rf"(?:meri|mari)\s+(?:(?:laptop|pc)\s+(?:ki|ni)\s+)?battery\s+(?:kitni|ketli)\s+(?:purani|juni){be}"):
        return "how old is my battery"
    if m(rf"(?:mera|maro|mari)\s+(?:last|aakhri|pichla|chhello)\s+(?:sawal|savaal|command)\s+(?:kya|shu|su){be}"):
        return "what was my last question"
    if m(rf"(?:kya\s+)?windows\s+(?:ka|ke|ki|nu|na)\s+(?:koi|koy|naya|navu)?\s*updates?(?:\s+(?:aaya|baaki|baki|aavyu))?{be}"):
        return "is there a windows update"
    if x := m(rf"(?:sabse|sauthi)\s+(?:zyada|jyada|jada|vadhare)\s+(?P<k>memory|ram|battery)\s+(?:kaun|kon|kya|konsa\s+app|kaunsi\s+app|kaunsa\s+app)\s+(?:le|kha|use\s+kar|vapre|khay)(?:\s+rah[aie])?{be}") \
            or m(rf"(?:kaun\s*sa|kaun\s*si|konsa|konsi|kai|kayi)\s+app\s+(?:sabse|sauthi)\s+(?:zyada|jyada|jada|vadhare)\s+(?P<k>memory|ram|battery)\s+(?:le|kha|use\s+kar|vapre|khay)(?:\s+rah[aie])?{be}"):
        return "which app is using the most battery" if x["k"].lower() == "battery" else "which app is using the most memory"
    if m(rf"(?:(?:mera|mere\s+paas|maru|mari\s+pase)\s+)?(?:kaun\s*sa|konsa|kayu|kyu)?\s*printer\s+(?:kaun\s*sa|konsa|kayu|kyu|laga|jod[ai])(?:\s+(?:laga|jod[ai]|hua))?{be}"):
        return "which printer do I have"
    if m(rf"(?:mera\s+|maru\s+)?keyboard\s+(?:kis|kaun\s*si|konsi|kai)\s+(?:language|bhasha)\s*(?:mein|me|ma|_ma|par|ka)?(?:\s+set)?{be}"):
        return "what's my keyboard language"
    if m(r"(?:kya\s+)?(?:meri\s+|mari\s+)?night\s?light\s+(?:on|chalu|band|off)\s+(?:hai|he|chh?e)(?:\s+kya)?"):
        return "is night light on"
    if m(rf"(?:tumhe|tumko|tujhe|aapko|tane|tamne)\s+(?:mere|mara)\s+(?:baare|bare|vishe)\s*(?:mein|me|ma|_ma)?\s+(?:kya(?:\s+kya)?|shu|su)\s+(?:pata|yaad|malum|maloom|khabar){be}"):
        return "what do you know about me"
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<d>aaj|aaje|kal|kale|is\s+hafte)\s+(?:(?:maine|humne|me|ame)\s+)?(?:kya(?:\s+kya)?|shu(?:\s+shu)?)\s+downloads?\s+(?:ki(?:ya|ye)|karyu)(?:\s+(?:hai|tha|hatu))?"):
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
    if x := m(r"(?:kya\s+|shu\s+)?(?:tum|tu|aap|tame)\s+(?:hamesha\s+)?(?:(?P<all>sab(?:\s*kuch)?|badhu)|(?:mer[iae]|mar[iau]|mujhe)(?:\s+(?:aa?wa+[zj]|baat(?:ein|e|en)?|vaato))?)\s+(?P<v>record\s+kar|sun|save\s+kar|store\s+kar)(?:t[aei]|o)?(?:\s+rah[aei])?(?:\s+(?:ho|hai|cho|che|hain))"):
        return "do you listen to everything i say" if x["all"] and x["v"].lower().startswith("sun") else "do you record what i say"
    if x := m(r"(?:(?:mer[aei]|mar[uio])\s+)?(?:a+khri|akhiri|last|pichhl[ai]|chh?ell[uoi])\s+(?P<k>reminder|alarm)\s+(?:kya|kaun\s?sa|shu|su|kayu)\s+(?:tha|thi|hatu|hato)"):
        return f"what was my last {x['k'].lower()}"
    if m(r"(?:mer[iae]|mar[iuo])\s+(?:baat(?:ein|e|en)?|vaat|aa?wa+[zj]|ava+[zj])\s+(?:kaun|kon|koi)\s+(?:sun|sambh(?:a|e)?l)\w*(?:\s+raha)?(?:\s+(?:hai|che|chhe))?"):
        return "who can hear me"
    if x := m(r"(?:(?:mer[aei]|mar[aiu])\s+)?(?P<k>downloads|documents|photos|videos|screenshots)\s+(?:kaha+n?|kya+)\s+ja+(?:t[ei]|y)(?:\s+(?:hai+n?|che|chhe))?"):
        return f"where do my {x['k'].lower()} go"
    if m(rf"(?:mer[aei]|mar[aiou])\s+(?:birthday|bday|jana?m\s?din|jana?mdivas)\s+(?:{IN}|ko|ke\s+liye|tak|aane\s+mein)\s+(?:kitn[ae]|ketl[ao])\s+(?:din|divas)(?:\s+(?:baa?ki|bach[ae]|rah[aei]))?(?:\s+(?:hai+n?|che|chhe))?"):
        return "how many days until my birthday"
    if x := m(r"(?:mer[aei]|mar[aiou]|hamar[aei]|amar[aiou])\s+(?P<k>(?:[a-z][\w-]*\s+){1,2}(?:password|pass\s?code|pin|otp|code))\s+(?:(?P<q>kya|shu|su)\s+(?:hai|che|chhe|tha|hatu|hato)|(?P<v>(?=\S*\d)\S{3,40})(?:\s+(?:hai|che|chhe)|\s+(?P<keep>yaad\s+(?:rakh\w*|raakh\w*))))"):
        return f"what is my {x['k'].lower()}" if x["q"] else f"{'remember ' if x['keep'] else ''}my {x['k'].lower()} is {x['v']}"
    if m(r"(?:mer[iae]|mar[iu])\s+(?:umm?ar|umr|age)\s+(?:kitn[ia]|kya|ketli|shu)(?:\s+(?:hai|che|chhe))?"):
        return "how old am i"
    if x := m(rf"(?:(?:mujhe|mane)\s+)?{_MINE}{_WHAT}(?:\s+(?:se|na|thi|ke|ka|nu|ko)(?:\s+(?P<n>ek|do|teen|be|tran|\d{{1,2}})\s+(?P<u>din|divas|hafte|hafta|athvadi[ya]+)\s+(?:pehle|pahle|pehla|pahela|aagal))?)?\s+(?:yaad\s+(?:dila(?:na|o|\s?dena)|karana|karav(?:jo|ajo|o|vanu))|remind\s+kar(?:na|o|jo))"):
        if x["day"]:
            n = {"ek": "one", "do": "two", "be": "two", "teen": "three", "tran": "three"}.get((x["n"] or "").lower(), x["n"])
            back = f"{n} {'day' if x['u'][0].lower() == 'd' else 'week'}{'' if n in ('one', '1') else 's'} before" if n else "of"
            return f"remind me {back} {_whose(x)}"
    if x := m(r"(?:(?:mujhe|mane)\s+)?(?P<n>(?!(?:(?:is|us|un|in|sab)(?:ko|e|se)?|mere|apne|ene|emne|tene|badha\w*|kis)\b)[^\W\d_]+)\s+(?:ke\s+|na\s+)?na+m\s+(?:se|thi)\s+(?:bula(?:o|na|ya\s+karo)|bolav(?:o|jo))"):
        return f"call me {x['n']}"
    if m(r"(?:mer[iae]|mar[iau])\s+aa?wa+[zj]\s+(?:kaha+n?|kya)\s+ja+(?:ti|y|i)(?:\s+(?:hai|che))?"):
        return "where does my voice go"
    d_ = r"(?P<d>aaj|aaje|kal|gaikale)"
    if (x := m(rf"(?:maine\s+|me\s+)?(?:jo\s+)?{d_}\s+(?:maine\s+|me\s+)?(?:jo\s+)?(?P<k>file|pdf|document|photo)\s+(?:maine\s+)?(?:bana(?:yi|i|ya)|save\s+ki)(?:\s+(?:thi|tha|hai))?\s+(?:(?:wo|woh|use|usko)\s+)?(?P<v>{SHOW}|{FIND})")) or \
       (x := m(rf"{d_}\s+banav(?:eli|elo|elu|i\s+hati\s+(?:e|te))\s+(?P<k>file|pdf|document|photo)\s+(?P<v>{SHOW}|{FIND})")) or (x := m(rf"{d_}\s+wal[ia]\s+(?P<k>file|pdf|document)\s+(?P<v>(?!{OPEN}){SHOW}|{FIND})")):
        return f"{'open' if re.match(OPEN, x['v'], re.I) else 'find'} the {x['k'].lower()} i {'had open' if re.search(r'wal[ia]', x[0], re.I) else 'made'} {'today' if x['d'].lower().startswith('aaj') else 'yesterday'}"
    if x := m(rf"{d_}\s+(?:ki|ke|ni|na)\s+(?:sab\s+|saari\s+|badhi\s+)?files?\s+(?:{SHOW}|{FIND})"):
        return f"which files did i open {'today' if x['d'].lower().startswith('aaj') else 'yesterday'}"
    if x := m(rf"(?:(?:mer[aei]|mar[aiou]|apn[aei])\s+)?(?:bluetooth\s+)?(?P<w>head\s?phones?|ear\s?phones?|ear\s?buds|speakers?)(?:\s+ko)?\s+(?P<v>connect|disconnect|pair)\s+{DO}"):
        return f"{x['v'].lower()} my {'speaker' if x['w'].lower().startswith('s') else 'headphones'}"
    if x := m(rf"(?:(?:mer[aei]|mar[aiou]|apn[aei])\s+)?(?:(?P<g>gaan[ae]|music|songs?|geet)\s+|(?:sound|audio|aawaa?[zj]|awaa?[zj])\s+)?(?:(?:mer[aei]|mar[aiou]|apn[aei])\s+)?(?:(?P<h>head-?\s?phones?|ear-?\s?phones?|earbuds|airpods)|speakers?)\s+(?:{IN}|se|thi)\s+(?:{DO}|chala(?:o|vo|\s+do|\s+de)|{PLAY})"):
        to = "headphones" if x["h"] else "speakers"  # ("gaana headphones pe chalao" searched for a track called so, 2027-01-01)
        return f"play music on my {to}" if x["g"] else f"switch the sound to my {to}"
    if x := m(rf"(?:(?:mera|meri|maru|maro|mari|apna)\s+)?(?P<x>mic|mike|microphone|speakers?|internet|net)(?:\s+(?:ko|ne))?\s+(?:(?P<on>{START})|(?:band|bandh|off|mute)\s+{DO})"):  # no apps to open or close
        k = x["x"].lower()
        return f"turn {'on' if x['on'] else 'off'} {'my mic' if k.startswith('mi') else 'the internet'}" if k[0] != "s" else f"{'unmute' if x['on'] else 'mute'} the sound"
    made = rf"(?:bana\s*(?:o|do|de|dena|iye|vo|vi\s+do)|banavo|create\s+{DO}|{DO})"
    place = r"(?:(?:(?:mere|mara)\s+)?(?P<at>desktop|documents?|downloads?|pictures)(?:\s+(?:pe|par|per|mein|me|ma)|_ma)\s+)"
    new = r"(?:(?:ek|1)\s+)?(?:(?:naya|navu|nayaa|new)\s+)?folder"
    if (x := m(rf"{place}?{new}\s+{made}(?:\s+(?P<n>[\w][\w -]{{0,40}}?)\s+(?:naam|name|nam)\s+(?:ka|se|nu|thi))?") or m(rf"{place}?(?!(?:is|iss|aa|ye|yeh|naye?|wo|us)\b)(?P<n>[\w][\w -]{{0,40}}?)\s+(?:naam|name|nam)\s+(?:ka|se|nu|thi)\s+{new}\s+{made}")
            or m(rf"{new}\s+{place}{made}")):  # "desktop pe ek folder banao project naam ka" (2026-12-31: the translating AI)
        n = re.sub(r"\s+(?:ke|ka|ki|na|nu)$", "", own(x, "n"), flags=re.I) if "n" in x.re.groupindex and x["n"] else ""
        return f"make a {'' if n else 'new '}folder{f' named {n}' if n else ''}{' on my desktop' if (x['at'] or '').lower() == 'desktop' else ' in my ' + x['at'].lower().rstrip('s') + 's' if x['at'] else ''}"
    if m(rf"(?:(?:screen|video|meri|mari)\s+)?recording\s+(?:band|bandh|stop|khatam)\s+{DO}|recording\s+(?:roko|rok\s+do|atkavo)"):
        return "stop the recording"
    if m(rf"(?:(?:ye|yeh|is|aa)\s+)?(?:(?:page|tab|website|site)\s+(?:ko\s+|ne\s+)?)?(?:refresh|reload)\s+{DO}"):
        return "refresh the page"
    if x := m(rf"(?:(?:mera|meri|maru|mari)\s+)?(?:(?P<a>[\w-]{{3,30}})\s+(?:wal[ai]\s+|vali\s+)?file|file\s+(?P<b>[\w-]{{3,30}}))\s+(?:kahan|kaha|kidhar|kya)(?:\s+(?:pe|par))?{be}"):
        k = "a" if x["a"] else "b"
        if x[k].lower() not in ("mera", "meri", "maru", "mari", "ek", "koi", "woh", "wo", "vo", "us", "ye", "yeh", "aakhri", "last", "pichhli", "pichli", "nayi", "purani", "badi", "sabse", "konsi", "kaunsi", "teri", "tera", "uski", "iski", "unki", "inki", "tumhari", "aapki", "hamari", "tari", "tamari", "saari", "sari", "sab", "doosri", "dusri", "dono", "save", "gayab", "kal", "aaj", "abhi", "zip", "pdf", "excel", "word", "wali"):
            return f"where is my {own(x, k)} file"
    if m(rf"(?:maine|me|mene)\s+(?:kya(?:\s+kya)?|kuch|shu|kai)\s+miss\s+(?:kiya|kia|kar\s+diya|karyu|kari\s+didhu)(?:\s+kya)?{be}") or m(rf"(?:mere|mari|mara)\s+(?:peeche|piche|pichhe|pachhal|bina|vina|jaane\s+ke\s+baad|gaya\s+pachhi)\s+(?:kya(?:\s+kya)?|kuch|shu|kai)\s+(?:hua|thayu)(?:\s+kya)?{be}") \
            or m(rf"jab\s+(?:main|mai|me)\s+(?:nahi|nahin|bahar|door)\s+(?:tha|thi)\s+(?:tab\s+|to\s+)?(?:kya(?:\s+kya)?|kuch)\s+hua(?:\s+kya)?{be}") or m(rf"(?:kuch|kai|kuchh)\s+(?:naya|nayi|navu)\s+(?:hai|he|chhe|che)(?:\s+(?:kya|mere\s+liye))?") or m(rf"(?:mere\s+liye\s+)?koi\s+(?:update|nayi\s+khabar)\s+(?:hai|he)(?:\s+(?:kya|mere\s+liye))?"):
        return "what did I miss"
    MY, DAY_ = r"(?:(?:mera|meri|mere|maru|maro|mari|mara)\s+)?", {"aaj": "today", "aaje": "today", "kal": "yesterday", "gaikale": "yesterday", "is hafte": "this week", "aa athvadiye": "this week"}
    if x_ := m(rf"(?:mera|meri|mari|maru)\s+(?P<x>to\s?-?\s?do|shopping|grocery|packing|reading|watch)\s*list\s+(?:kya|shu){be}") or m(rf"(?:mera|meri|mari|maru)\s+(?P<x>(?:to\s?-?\s?do|shopping|grocery|packing|reading|watch)\s*)?list\s+ma\s+(?:shu|kya)(?:\s+(?:shu|kya))?{be}"):
        k_ = (x_["x"] or "").strip().lower()
        return f"what's on my {re.sub('to.?.?do', 'to-do', k_) + ' ' if k_ else ''}list"
    if m(rf"(?:maine\s+|me\s+)?(?:apne\s+|mere\s+|mari\s+)?(?:last|aakhri|akhri|pichh?le|chelli)\s+notes?\s+(?:me|mein|mai|ma)\s+(?:kya|shu)\s+(?:likha|lakhyu|lakhelu|hai|tha|hatu){be}"):
        return "read my last note"
    if x_ := m(rf"(?P<d>aaj|kal|is\s+hafte|aaje|gaikale|aa\s+athvadiye)\s+(?:maine\s+|me\s+)?(?:kitne|ketli|ketla)\s+notes?\s+(?:banaye|banayi|likhe|likhi|lakhi|lakhya|banavi){be}"):
        return f"how many notes did I make {DAY_[' '.join(x_['d'].lower().split())]}"
    if x_ := m(rf"{MY}(?P<d>aaj|kal|is\s+hafte|aaje|gaikale|aa\s+athvadiye)\s*(?:ke|ki|ka|na|ni)\s+{MY}notes?(?:\s+(?:dikhao|batao|batavo|padho|dikha\s+do|bata\s+do))?"):
        return f"show my notes from {DAY_[' '.join(x_['d'].lower().split())]}"
    if x_ := m(rf"(?:(?:aaj\s+)?(?:subah|savare)\s+)?{MY}(?P<k>alarm|timer|reminder)\s+(?:baja|baji|vagyu|vagyo)(?:\s+(?:tha|thi|hatu))?(?:\s+(?:kya|ke\s+nahi))?"):
        return f"did my {x_['k'].lower()} ring"
    if m(rf"{MY}research\s+(?:puri\s+|pura\s+|puru\s+|poori\s+)?(?:(?:ho|thai)\s+(?:gaya|gayi|gai|gayu)|khatam\s+(?:hui|hua|ho\s+gayi|ho\s+gaya)|ban\s+gayi|taiyar\s+(?:hai|che)|kahan\s+tak\s+(?:pahunchi|hui))(?:\s+(?:kya|hai|hai\s+kya|ke\s+nahi))?"):
        return "is my research ready"
    if m(r"(?:kya\s+)?(?:(?:tum|tu|aap|tame)\s+)?(?:mujhe\s+|mane\s+|meri\s+baat\s+)?(?:sun\s+(?:(?:rahe|rahi|raha)|(?:sakte|sakti|sakta))\s+(?:ho|hai)|sa[mn]bhl?[ao]?l?[oe]\s+ch?h?[oe])(?:\s+(?:kya|ke\s+nahi))?"):
        return "are you listening"
    if m(r"(?:kya\s+)?(?:(?:tumhe|tujhe|aapko|tamne|tane)\s+)?(?:meri|mari|maro)\s+(?:awaaz|awaz|aawaz|avaj|awaj)\s+(?:(?:aa|sunai\s+de)\s+(?:rahi|raha)\s+hai|aave\s+ch?he|sambhlay\s+ch?he)(?:\s+(?:kya|ke\s+nahi))?"):
        return "can you hear me"
    if m(r"(?:tum|tu|aap|tame)\s+(?:kab\s+se|kyarthi|kyar\s+thi)\s+(?:chal\s+(?:rahe|rahi|raha)\s+(?:ho|hai)|chalu\s+(?:ho|hai|ch?h?o))"):
        return "how long have you been running"
    if x_ := m(r"(?P<d>kal\s+)?(?:main|mai|maine|me|hu)\s+(?P<e>kal\s+)?(?:kya\s+kar\s+(?:raha|rahi)\s+(?:tha|thi)|shu\s+kart[oi]\s+hat[oi]|kahan\s+tak\s+pahunch[ai]\s+(?:tha|thi)|kahan\s+(?:chhoda|choda|ruka|ruki)\s+(?:tha|thi))"):
        return "what was I doing yesterday" if x_["d"] or x_["e"] else "where did I leave off"
    if m(r"(?:(?:tum|tu|aap|tame)\s+)?(?:abhi|atyare)\s+(?:(?:tum|tu|aap|tame)\s+)?(?:kya\s+kar\s+(?:rahe|rahi|raha)\s+(?:ho|hai)|shu\s+karo\s+(?:cho|chho))"):
        return "what are you working on"
    if m(rf"(?:maine|me|mene|hamne|humne)\s+(?:tumse|tujhse|aapse|tamari\s+sathe)\s+(?:last|aakhri\s+baar|akhri\s+baar|chelle)\s+kab\s+baat\s+(?:ki|kari)(?:\s+(?:thi|hati))?"):
        return "when did we last speak"
    if m(rf"(?:aaj\s+)?(?:maine\s+|me\s+)?{MY}(?:laptop|pc|computer)\s+(?:aaj\s+)?kab\s+(?:chalu|on|start|shuru)\s+(?:kiya|hua|kiya\s+tha|hua\s+tha)"):
        return "when did I turn on my laptop today"
    if m(rf"(?:sabse|sauthi)\s+(?:(?:bhari|bhaari|heavy)|(?:zyada|jyada|vadhu|vadhare)\s+(?:memory|ram)\s+(?:lene\s*wal[ai]|khane\s*wal[ai]|leti|leto|khati))\s+(?:app|program)\s+(?:ko\s+|ne\s+)?(?:band|bandh|close)\s+{DO}"):
        return "close the heaviest app"
    if m(rf"(?:(?:mera|meri|maru|maro|mari)\s+)?(?:agla|agli|pehla|pahla|aagla|aaglu|pehlu)\s+reminder\s+(?:kab(?:\s+ka)?|kaun\s*sa|kya|kyare|kayu|shu){be}"):
        return "which reminder is next"
    if x := m(rf"(?:(?:mera|meri|maru|mari)\s+)?(?P<x>wi-?\s?fi|bluetooth|night\s?light|(?:mobile\s+)?hot\s?spot|(?:air|aero)\s?plane\s+mode|flight\s+mode)(?:\s+(?:ko|ne))?\s+(?:(?P<on>{START})|(?:band|bandh|off)\s+{DO})"):
        return f"turn {'on' if x['on'] else 'off'} {'wifi' if x['x'].lower().startswith('wi') else x['x'].lower()}"
    the = r"(?:is|iss|ye|yeh|aa)\s+(?P<k>file|folder)"  # what is open or selected in the folder window in front ("is folder mein kya hai", 2026-12-29)
    folders = r"(?:(?:(?:mera|meri|mere|maru|mari)\s+)?(?P<f>downloads?|desktop|documents|pictures|videos|music)(?:\s+folder)?|(?:is|iss|ye|yeh|aa)\s+folder)"
    if x := m(rf"{folders}\s+{IN}\s+(?:(?P<n>kitni|kitne|ketli|ketla)\s+(?:files?|cheez\w*)|(?:kya(?:\s+kya)?|shu|su|kaun\s*si\s+files?|kon\s*si\s+files?))\s*(?:hai|hain|he|chhe|che)?"):
        where = f"my {x['f'].lower().removesuffix('s') + 's' if x['f'].lower().startswith('download') else x['f'].lower()}" if x["f"] else "this folder"
        return f"how many files are in {where}" if x["n"] else f"what's in {where}"
    # how a folder shows its files, and the one that stands out (2026-12-29): "is folder ko date se sort karo", "downloads ki sabse badi file kholo"
    at = lambda x, inside="in ": f"{inside}my {x['f'].lower().removesuffix('s') + 's' if x['f'].lower().startswith('download') else x['f'].lower()}" if x["f"] else f"{inside}this folder"  # noqa: E731
    if x := m(rf"(?:{folders}\s+(?:ki\s+files?\s+)?(?:ko\s+|ne\s+)?)?(?P<by>name|naam|size|date|tarikh|type)\s+(?:se|ke\s+hisa+b\s+se|wise|pramane|thi)\s+(?:sort|arrange|jama|laga|goth\w*|lagao)\s*(?:{DO}|do|o)?"):
        return f"sort {at(x, '') if x['f'] else 'this folder'} by {({'naam': 'name', 'tarikh': 'date'}).get(x['by'].lower(), x['by'].lower())}"
    if x := m(rf"{folders}\s+(?:ki\s+files?\s+)?(?:ko\s+|ne\s+)?(?:(?:alag\s+(?:alag\s+)?)?folders?\s+(?:mein|me|ma)\s+(?:sort|arrange|jama|goth\w*|baa?nt)\s*(?:{DO}|do|o)?|(?:organi[sz]e|saaf|saf)\s+{DO})"):
        return f"organize {at(x, '')}"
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
    of, did = r"(?:is|iss|ye|yeh|aa)\s+(?P<k>file|document|pdf|photo|video)", r"(?:\s+(?:thi|tha|hai|he|chhe|che|gay[aio]))*"  # how big, since when, where it is (2027-01-01)
    if x := m(rf"{of}\s+(?:(?:kitn[aei]|ketl[iau])\s+(?:bad[aie]|mot[iau])|(?:ka|nu)\s+size(?:\s+(?:kya|kitn[ai]|ketlu|shu|su))?){did}"):
        return f"how big is this {x['k'].lower()}"
    if x := m(rf"{of}\s+(?:maine\s+|mene\s+|me\s+)?(?:kab|kyare)\s+(?:(?P<d>download)(?:\s+(?:k[iy]a?|kiya|kari|karyu|hu[iae]|thai|thayu))?|ban[aio]|banay[aio]|banavi|banavyu){did}"):
        return f"when did i download this {x['k'].lower()}" if x["d"] else f"when was this {x['k'].lower()} made"
    if x := m(rf"{of}\s+(?:kahan|kaha|kyan|kidhar)\s+(?:save\s+|rakh[ai]\s+)?(?:hai|he|chhe|che|hui|hua)(?:\s+(?:hai|he))?"):
        return f"where is this {x['k'].lower()}"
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
    if x := m(r"(?:aaj\s+(?:ka\s+)?)?(?P<a>dollar|euro|pound)\s+(?:ka|no|nu)\s+(?:aaj\s+ka\s+)?(?:rate|bhav|bhaav)\s+(?:(?:kya|kitna|shu|su|ketlo)\s+(?:hai|he|chhe|che)|" + TELL + ")"):
        return f"what's the {x['a'].lower()} rate today"
    if m(r"(?:(?:mera|mara|maru)\s+)?(?:internet|net)\s+(?:chal\s+raha\s+(?:hai|he)|chalu\s+(?:hai|he|chhe|che)|chale\s+(?:chhe|che))(?:\s+(?:kya|ke\s+nahi|ya\s+nahi))?"):
        return "is my internet working"
    if x := m(r"(?P<d>\d{1,2}\s+[a-z]+(?:\s+\d{4})?|christmas|new\s+year|independence\s+day|republic\s+day|diwali|holi|uttarayan)\s+(?:ko\s+|ka\s+|na\s+|ne\s+)?(?:kaun\s?sa|konsa|kayo|kyo)\s+(?:din|vaar|var|divas)\s+(?:hai|he|hoga|chhe|che|hase)"):
        return f"what day is {x['d'].lower()}"
    if m(r"(?:(?:agla|next)\s+)?(?:naya|nayaa|naye)\s+saal\s+(?:kab|kyare)\s+(?:hai|he|aa\s*(?:rahi|raha)\s+hai|aaye?ga|shuru\s+(?:hoga|hota\s+hai))"):
        return "when is new year"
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
    if x := m(rf"{MY}{LAST}\s+(?P<k>screen\s?shot|photo|picture|video|pdf|download)\s+(?:ko\s+|ne\s+)?(?P<a>[\w.+-]{{2,20}})\s+{IN}\s+(?:{OPEN}|{SHOW}|chala(?:o|do|\s+do)|edit\s+{DO})"):
        return f"open my last {x['k'].lower()} in {x['a']}"
    if m(rf"(?:(?:mer[aei]|mar[aiou]|apn[aei]|is|aa|ye)\s+)?screen\s+(?:(?:ko|ne|ka|ki|nu)\s+)?(?:video\s+)?record(?:ing)?\s+(?:{DO}|(?:chalu|shuru|start|on)\s+{DO})"):
        return "record my screen"
    if m(rf"{MY}(?:{LAST}\s+)?(?:screen\s?shot|ss)\s+(?:kahan|kaha|kidhar|kyan|kya\s+jagah)(?:\s+(?:pe|par|save|store|rakha|kiya|hua|gaya|gayu|karyu|thayu|hai|he|chhe|che)){{1,3}}"):  # (2026-12-31: an agent was sent to look)
        return "where is the screenshot"
    if m(rf"{MY}(?:{LAST}\s+)?(?:screen\s?shot|ss)\s+(?:ko\s+|ne\s+)?(?:{SHOW}|{OPEN})"):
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
    if x := m(rf"(?:(?:is|iss|ye|yeh|aa|this)\s+(?P<here>pdf|document|file|photo|picture|image|screen\s?shot)|{MY}(?:(?P<last>{LAST})\s+(?P<k>pdf|document|screen\s?shot)|(?P<n>(?!{LAST}\b)[a-z0-9][\w-]*(?:\s+[\w-]+){{0,3}}?)\s+(?P<f>pdf|document|ppt|presentation|spreadsheet)))(?:"
              rf"(?P<sum>\s+(?:(?:ka|ki|ko|nu|no|ne)\s+)?(?:summary|summari[sz]e|saar|saransh)(?:\s+(?:{DO}|batao|bata\s*do|de\s*do|do|dikhao|aapo|likho|banao))?)|"
              rf"\s+(?:ko\s+|ne\s+|ka\s+)?(?P<to>hindi|english|gujarati|marathi){in_it}\s+(?:(?:translate|anuvad)\s+{DO}|batao|bata\s*do|samjhao|kaho|kahejo)|"
              rf"{in_it}\s+(?P<w>(?:.*\s)?(?:kya|kitn[aei]|kab|kaun|shu|su|ketl[aiou]|kyare|kon)\b.*))"):
        if x["here"]:  # (the one selected in the folder in front of them; "how many pages" and "who is in it" are other questions)
            it = f"this {x['here'].lower()}"
            if x["sum"] or x["to"] or re.fullmatch(r"(?:kya|shu|su)(?:\s+(?:kya|likha|likhu|lakhelu|lakhyu|hai|he|hua|chhe|che))*", x["w"].strip(), re.I):
                return f"summarize {it}" if x["sum"] else f"translate {it} to {x['to'].lower()}" if x["to"] else f"what does {it} say"
        elif not (x["n"] and (_NOT.search(x["n"]) or re.search(r"\b(?:ko|ne|se|is|us|ye|yeh|wo|woh|aa|ek|koi)\b", x["n"], re.I))):
            it = f"my {own(x, 'n')} {x['f'].lower()}" if x["n"] else "my last screenshot" if x["k"].lower().startswith("screen") else f"the last {x['k'].lower()} I downloaded"
            return f"summarize {it}" if x["sum"] else f"translate {it} to {x['to'].lower()}" if x["to"] else f"what does {it} say"
    send = rf"(?:bhej(?:o|na|iye|{AUX[3:-1]})?|mokl(?:o|jo)|mokli\s+(?:do|aapo)|send\s+{DO})"
    to = r"(?:(?:(?:mer[ea]|mar[ae]|apne)\s+)?(?:phone|mobile)\s*(?:_ma|\s(?:pe|par|per|pr|mein|me|main|ma|ko))\s+)"
    if m(rf"(?:is|iss|ye|yeh|aa)\s+(?:web\s*)?(?:page|website|site|link|video)\s+(?:ko\s+|ka\s+link\s+|ne\s+)?{to}{send}"):
        return "send this page to my phone"
    if m(rf"(?:(?:ise|isko|isse|ye|yeh|wo|use|usko|usse|aa|aane|ene|tene)\s+)?{to}{send}"):  # "screenshot lo aur mere phone par bhejo"
        return "send it to my phone"
    me = re.search(r"\b(?:mujhe|muje|mane)\b", line[:a], re.I) or re.search(to, c + " ", re.I)  # (said to whom: _LEAD has "mujhe" already)
    if x := me and m(rf"{to}?{MY}(?:(?P<last>{LAST})\s+(?P<k>download|photo|picture|selfie|screen\s?shot|pdf|file|video)|(?P<n>(?!{LAST}\b)[a-z0-9][\w-]*(?:\s+[\w-]+){{0,3}}?)\s+(?P<f>pdf|file|document|ppt|presentation))\s+(?:ko\s+|ne\s+)?{to}?{send}"):
        if x["n"] and not _NOT.search(x["n"]) and not re.search(r"\b(?:ko|ne|se)\b", x["n"], re.I):  # ("Amit ko lease pdf": to somebody else)
            n = re.sub(r"\s+(?:k[iae]|n[aiu]|[wv]al[iae])$", "", own(x, "n"))  # ("school ki pdf": its name is "school")
            return f"send me my {n} {x['f'].lower()}"
        if x["last"]:
            k = x["k"].lower().replace("screen shot", "screenshot")
            return "send me my last " + {"picture": "photo", "selfie": "photo", "pdf": "pdf I downloaded", "file": "download", "video": "video I downloaded"}.get(k, k)
    # one file by which it is (the last one, the one that just came, one of a name) and what to do with it (2026-12-30: "last document print karo", "goa ki photos delete karo" were lost)
    kind = r"(?:file|pdf|document|doc|photo|picture|screen\s?shot|video|recording|zip|(?:excel|word)\s+(?:file|document)|presentation)"
    came = (rf"(?=.*\b(?:jo|{kind})\b)(?:maine\s+|mene\s+)?(?:jo\s+)?(?:(?P<j1>{kind})\s+)?(?:maine\s+|mene\s+)?(?:(?:abhi(?:\s+abhi)?|hamna(?:\s+j)?)\s+)?(?:(?P<j2>{kind})\s+)?(?P<how>download|save)\s+(?:ki|kiya|kari|karyu|kareli?|hui|hua|thayeli?|thai)"
            rf"(?:\s+(?:hui|hua|hai|he|thi|tha|chhe))*(?:\s+(?P<j3>{kind}))?(?:\s*,?\s+(?:wo|woh|use|usko|usse|te|tene|ene))?")
    named = r"(?P<g>(?!(?:aaj|aaje|kal|pars\w*|pichh?l\w*|gay\w*|is|iss|us|ye|yeh|aa|wo|last|saar[iea]|sab|badh[aie]|downloads?|desktop|documents?|pictures?|videos?|folder|mer\w|mar\w|maine|jo|abhi|\w+day)\b)[a-z][\w-]*(?:\s+[\w-]+)?)\s+(?:ki|ke|ka|na|ni|nu|wal[iae]|val[iae])\s+(?P<gk>photos|pictures|screenshots|videos|pdf|document|file)"
    its = rf"(?:{MY}{LAST}\s+(?P<l>{kind}|folder)|{came}|{MY}{named})(?:\s+(?:ko|ne))?\s+"
    if x := m(its + rf"(?:(?P<p>print\s+(?:{DO}|nikaa?lo|nikaa?l\s+do|kaa?dho))|(?P<c>copy\s+{DO})|(?P<d>(?:delete|remove)\s+{DO}|hata\s*(?:o|do)|mita\s*(?:o|do)|kadhi\s+nakho)|(?P<o>{OPEN})|(?P<w>(?:kahan|kaha|kyan)(?:\s+(?:hai|he|hain|chhe|che|gayi|gaya|gai))?)|{to}{send})"):
        if not (x["g"] and _NOT.search(x["g"]) or x["o"] and x["l"] and x["l"].lower() not in ("document", "doc", "file", "folder")):  # (opening the last photo or PDF has its own words further down)
            it = f"my last {x['l'].lower()}" if x["l"] else f"the {(x['j1'] or x['j2'] or x['j3'] or 'file').lower()} i just {'saved' if x['how'].lower() == 'save' else 'downloaded'}" if x["how"] else f"my {own(x, 'g')} {x['gk'].lower()}"
            return f"where {'are' if it.endswith('s') else 'is'} {it}" if x["w"] else f"{'print' if x['p'] else 'copy' if x['c'] else 'delete' if x['d'] else 'open'} {it}" if x["p"] or x["c"] or x["d"] or x["o"] else f"send {it} to my phone"
    if m(r"(?:maine\s+|mene\s+)?(?:wo\s+|woh\s+|te\s+)?file\s+(?:kahan|kaha|kyan)\s+save\s+(?:ki|kari|kiya)(?:\s+(?:thi|tha|hai|hati))?"):
        return "where did i save that file"
    if m(rf"(?:jo\s+)?(?:(?:link|url)\s+(?:maine\s+|mene\s+)?|(?:maine\s+|mene\s+))(?:jo\s+)?(?:link\s+)?(?:abhi\s+)?copy\s+(?:kiya|ki|kia|kari|karyo|kareli?)(?:\s+(?:hai|thi|tha|chhe))?(?:\s+(?:wo|woh|use|usko|te|tene))?\s+{OPEN}|(?:copy\s+(?:kiya|kiya\s+hua|ki\s+hui|kareli?)|copied)\s+(?:link|url)\s+(?:ko\s+|ne\s+)?{OPEN}"):
        return "open the link i copied"
    if x := m(rf"(?:(?:saar[ei]|sab|mer[ei]|mari|badhi)\s+)*(?P<n>notifications?|do\s+not\s+disturb|dnd)\s+(?:(?P<on>{START})|(?:{STOP}|{CLOSE}|off\s+{DO}))"):
        return f"turn {'on' if x['on'] else 'off'} {'notifications' if x['n'].lower().startswith('n') else 'do not disturb'}"
    if x := m(rf"(?P<a>vlc|media\s+player)\s+(?:{IN})\s+{MY}{LAST}\s+(?P<k>video|recording|song)\s+(?:{PLAY}|{RUN}|{OPEN})"):
        return f"open {x['a'].lower()} and play my last {x['k'].lower()}"
    if m(rf"{MY}{LAST}\s+(?:gaana|gana|song|geet|track)\s+(?:phir\s?se|fir\s?se|dobara|wapas|vapas|fari(?:\s+thi)?|pachhu)\s+(?:{PLAY}|{RUN})|chh?ell?[aou]\s+(?:gaana|gana|song|geet)\s+(?:{PLAY}|{RUN})"):
        return "play the last song again"
    if x := m(rf"(?:mujhe\s+|mane\s+)?(?:(?P<n>\S.*?)\s+(?:(?:ka|ki|ke|ke\s+liye|nu|vishe|ke\s+baare\s+mein)\s+)?)?(?:yaad\s+(?:dilana|dilaana|karana|karavanu|apavanu)|remind\s+(?:karna|karvanu))\s+(?:{STOP}|{CLOSE})"):
        return f"stop reminding me about {own(x, 'n')}" if x["n"] else "stop reminding me"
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
    # their day (2027-01-01); "aaj mera plan hai" tells something, it asks nothing
    if (x := m(rf"(?:(?:mera|maro|maru)\s+)?(?P<d>aaj|aaje|aj|aje|kal|kaal|kale)[\s_]+(?:(?:mera|maro|maru|ka|no|nu)\s+)?(?:(?P<q>kya|shu)\s+)?plan(?:\s+(?P<r>kya|shu))?(?:\s+(?:hai|he|chhe|che))?(?P<t>\s+{TELL})?")) and (x["q"] or x["r"] or x["t"]) \
            or (x := m(r"(?:(?:mujhe|mujhko|mare|mane)\s+)?(?P<d>aaj|aaje|aj|aje|kal|kaal|kale)\s+(?:(?:mujhe|mujhko|mare|mane)\s+)?(?:kya|shu)(?:\s+(?:kya|shu))?\s+(?:karna|karvanu|karvu)\s+(?:hai|he|chhe|che)(?:\s+(?:mujhe|mare))?")) and (x["d"][0].lower() == "a" or re.search(r"\b(?:mujhe|mujhko|mare|mane)\b", line, re.I)):
        return f"what do I have to do {'tomorrow' if x['d'][0].lower() == 'k' else 'today'}"
    if m(r"(?:aaj|aaje|aj|aje)\s+(?:(?:kaun\s?sa|konsa|kya|kayo|shu)\s+(?:din|var|vaar|divas)|(?:din|var|vaar|divas)\s+(?:kaun\s?sa|konsa|kya|kayo))(?:\s+(?:hai|he|chhe|che))?"):
        return "what day is it"
    if x := m(r"(?P<d>[c-z])\s+(?:drive|disk)\s+(?:(?:mein|me|main|ma|par|pe|ki|ka|ni)\s+)?(?:(?:kitn[aei]|ketl[aiou])\s+(?:jagah|jagya|space|khali)|(?:jagah|jagya|space)\s+(?:kitn[aei]|ketl[aiou]))(?:\s+(?:bachi|baaki|baki|khali|free))?(?:\s+(?:hai|he|chhe|che))?"):
        return f"how much space is left on my {x['d'].lower()} drive"
    if m(r"(?:kaun\s?s[aie]|konsa|konsi|kayi|kai|kya)\s+(?:app|application|cheez|program)\s+(?:(?:sabse\s+)?(?:zyada|jyada|zada|vadhu|vadhare|sauthi\s+vadhu)\s+)?battery\s+(?:kha|use|khay|vapre)\S*(?:\s+(?:rah[aie]|kar\s+rah[aie]|kare|kar[ei])){0,2}(?:\s+(?:hai|he|chhe|che))?"):
        return "which app is using the most battery"
    if x := m(rf"(?:(?:ye|yeh|isko|ise|aa|aane|(?P<it>use|usko|usse|wo|tene|ene))\s+)?(?P<do>copy|paste)\s+{DO}"):
        return f"copy {'it' if x['it'] else 'this'}" if x["do"].lower() == "copy" else "paste it"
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
    units = r"(?:acres?|gunthas?|hectares?|gaj|vaar|kms?|kilomet(?:er|re)s?|miles?|met(?:er|re)s?|feet|foot|ft|inch(?:es)?|kgs?|kilos?|grams?|pounds?|quintals?|(?:sq\.?|square)\s*(?:ft|feet|foot|yards?|m|met(?:er|re)s?)|lit(?:er|re)s?|ml|cups?)"
    if x := m(rf"(?P<n>(?:\d[\d.,]*(?:\s*(?:lakh|crore))?|ek|one)\s*{units})\s+{IN}\s+(?:kitn[aei]|ketl[aiu])\s+(?P<b>{units})(?:\s+(?:hot[aei]|thay|hai|hain|he|che|chhe|ho))*"):
        return "how many " + x["b"] + " in " + re.sub(r"^ek\b", "one", x["n"], flags=re.I)
    if m(r"(?:tum|aap|tu|tame)\s+(?:mere\s+liye\s+)?(?:kya|shu)(?:\s+(?:kya|shu))?\s+(?:kar|kari)\s+(?:sakt[aei]|shak[oae]|sako)(?:\s+(?:ho|hai|cho|chho|che|chhe))?"):
        return "what can you do"
    if m(rf"(?:(?:mer[aei]|mar[ou])\s+)?timer\s+(?:(?:khatam\s+hone\s+|puru\s+thava\s+)?{IN}\s+|ka\s+|no\s+)?(?:(?:abhi|haju|aur|hji)\s+)?(?:kitn[aei]|ketl[aiou])\s+(?:(?:time|samay|der|minutes?)\s+)?(?:(?:baa?ki|bach[aei]|bachyo)(?:\s+(?:hua|hai|he|chh?e))*|hai|he|chh?e)"):
        return "how much time is left on the timer"
    if x := m(rf"(?:speakers?|head\s?phones?)\s+(?:ko\s+)?(?:(?P<u>{UP})|{DOWN})"):
        return f"volume {'up' if x['u'] else 'down'}"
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
    if x := m(rf"(?P<x>chrome|brave|edge|whatsapp|notepad|word|excel|spotify|paint|vs\s?code)\s+(?:ka|ki|ke|nu|no)\s+(?:screen\s?shot|ss)\s+{TAKE}"):
        return f"take a screenshot of {x['x']}"
    if x := m(r"(?:(?:mere|meri|mara|mari)\s+)?(?:last|aakhri|akhri|chhella|chhelli)\s+(?P<x>screen\s?shot|ss|photo)\s+(?:mein|me|mai|ma|par|pe)\s+(?:kya|shu|su)\s+(?:likha|likhelu|likhyu)\s+(?:hai|he|chhe|che)"):
        return f"what does my last {'photo' if x['x'].lower() == 'photo' else 'screenshot'} say"
    if x := m(rf"(?:(?:mere|meri|mara|mari)\s+)?(?:last|aakhri|akhri|chhella|chhelli)\s+(?P<n>\d{{1,2}}|do|teen|tran|char|paanch|panch)\s+(?P<k>photos?|screen\s?shots?|ss)\s+(?:ka|ki|ke|ko|nu|no|ni|ne)\s+(?:ek\s+)?(?P<w>pdf|collage)\s+(?:mein\s+)?(?:bana\s*(?:o|do|de|dena)|banavo|bnao|{DO})"):
        n = {"do": 2, "teen": 3, "tran": 3, "char": 4, "paanch": 5, "panch": 5}.get(x["n"].lower(), x["n"])
        return f"make a {x['w'].lower()} of my last {n} {'photos' if x['k'].lower().startswith('photo') else 'screenshots'}"
    if m(r"(?:kya\s+)?(?:mera|mere|maru|mara)\s+(?:pc|laptop|computer)\s+(?:koi|koyi)\s+(?:use|istemal|istemaal|vapre|vaapre)(?:\s+(?:kar\s+raha|kare|karta|kari\s+rahyu))?\s+(?:hai|he|chhe|che)(?:\s+(?:kya|shu))?"):
        return "is anyone using my pc"
    if m(r"(?:kya\s+)?(?:(?:mer[aie]|mar[aiou]|my)\s+)?(?:(?:laptop|pc|computer)\s+k[aei]\s+)?charger\s+(?:(?:theek|thik|sahi)\s+se\s+)?(?:nahi\s+)?(?:(?:kaam|kam)\s+(?:nahi\s+)?kar\s+rah[ai]|chal\s+rah[ai]|laga|lagela|chalu|connected|connect)(?:\s+(?:hua|hai|he|chhe|che|kya|ke|nahi|nathi))*"):
        return "is my charger working"
    if m(r"(?:kya\s+)?(?:(?:mer[aie]|mar[aiou]|my)\s+)?(?:laptop|pc|computer)\s+(?:charge|charging)\s+(?:(?:kyu|kyun|kyon|kem)\s+)?(?:(?:nahi|nathi)\s+)?(?:ho\s+rah[aei]|thay|thatu|thai\s+rahyu)(?:\s+(?:hai|he|chhe|che|kya|ke|nahi|nathi))*"):
        return "is my laptop charging"
    # why it is slow, how long the battery lasts (2026-12-25)
    if m(r"(?:(?:mer[aie]|mar[aiu]|ye|yeh|aa|apna)\s+)?(?:laptop|computer|pc|system)\s+(?:(?:itn[aie]|aatl[aiu]|bahut|bohot|bahu|kyu|kyun|kyon|kem)\s+)*(?:slow|dheem[aiou]|hang)(?:\s+(?:kyu|kyun|kyon|kem))?"
         r"(?:\s+(?:chal\s+rah[aie]|chale|ho\s+(?:raha|gaya|gayi)|thai\s+gay[ou]|thay))?(?:\s+(?:hai|he|chhe|che))?"):
        return "why is my laptop so slow"
    x = m(r"(?:(?:mer[aie]|mar[aiou]|my|ye|yeh|aa)\s+)?(?:(?:laptop|pc|computer)\s+(?:k[aei]|n[aiou])\s+)?(?P<x>mic|maik|microphone|speaker|sound|aawaa?z|awaa?z|bluetooth)\s+(?:(?:theek|thik|sahi)\s+se\s+)?"
          r"(?:(?:kaam|kam)\s+(?:nahi|nahin|nai|nathi)\s+(?:kar|karta|karti|kartu)(?:\s+rah[aei])?|(?:nahi|nahin|nai)\s+(?:chal|aa)(?:\s*rah[aei]|t[aie])?|(?:kaam|kam)\s+(?:kartu|karto|karti)\s+nathi|(?:chaltu|chalto|aavto|aavtu|avto)\s+nathi)(?:\s+(?:hai|he|chhe|che))?")
    if x:  # (2026-12-31: what Windows can say about it, as in English)
        return "is my mic working" if x["x"].lower() in ("mic", "maik", "microphone") else "is my bluetooth on" if x["x"].lower() == "bluetooth" else "what's the volume"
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
    if m(r"(?:(?:mer[aie]|mar[aiu])\s+)?(?:(?:laptop|pc|computer)\s+(?:k[aei]|n[aiou])\s+)?(?:battery\s+(?:(?:abhi|haju|have)\s+)?(?:kitn[aei]|ketl[aiou])|(?:kitn[aei]|ketl[aiou])\s+battery)(?:\s+(?:bach[ai]|baki|baaki|left))?(?:\s+(?:hai|he|chhe|che))?(?:\s+(?:(?:e|ye|yeh)\s+)?" + TELL + r")?") or m(rf"(?:(?:mer[aie]|mar[aiu])\s+)?battery\s+{TELL}"):
        return "how much battery is left"
    # a drive that is full, two windows side by side, the last PDF (2026-12-24)
    if x := m(r"(?:(?:mer[aie]|maru|mari)\s+)?(?:(?P<d>[a-z])\s+drive|disk|hard\s*disk|storage)\s+(?:(?:kyu|kyun|kyon|kem)\s+(?:itn[ai]\s+|aatl[iu]\s+)?(?:bhar[aiu]?(?:\s+(?:gay[ai]|gai))?|bharel[iu]|full(?:\s+ho\s+gay[ai])?)|"
              r"(?:mein|me|ma|par|pe)\s+(?:kya\s+(?:bhara|jagah\s+le\s+raha)|shu\s+bharelu))(?:\s+(?:hai|he|hain|chhe|che))?"):
        return f"why is my {x['d'].lower() + ' drive' if x['d'] else 'disk'} full"
    if x := m(rf"(?P<a>\S+(?:\s\S+)?)\s+(?:aur|or|ane|and)\s+(?P<b>\S+(?:\s\S+)?)\s+(?:ko\s+|ne\s+)?(?:side\s+by\s+side|aas\s*paas|baju\s*ma)\s+(?:(?P<o>{OPEN})|rakho|rakh\s*do|rakhjo|{DO})"):
        return f"{'open' if x['o'] else 'put'} {x['a']} and {x['b']} side by side"
    if x := m(rf"(?:(?:mer[aie]|maru|mari)\s+)?(?:aakhri|akhri|last|latest|chhell[iuo]|chell[iuo])\s+(?P<k>pdf|excel|word\s+file|zip|powerpoint|ppt)(?:\s+(?:file|ko|ne))?\s+{OPEN}"):
        return f"open the last {x['k'].lower()}"
    if x := m(rf"{VOL}\s+(?P<n>{_LEVEL})\s*(?:%|percent|per\s+cent|taka)?(?:\s+{IN})?\s+(?:set\s+)?(?:{DO}|rakho|rakh\s+do|rakhjo)"):
        n = _LEVELS.get(x["n"].lower(), x["n"])
        return f"set volume to {n}" if int(n) <= 100 else None
    if x := m(rf"(?:{BIT}\s+)?(?:screen|display)(?:\s+(?:ko|ne))?(?:\s+(?:{BIT}|(?P<f>full)))?\s+(?:(?P<d>dim|dark)|bright)\s+{DO}"):
        return "brightness down" if x["d"] else "full brightness" if x["f"] else "brightness up"
    if m(rf"{LIT}\s+{UP}"):
        return "brightness up"
    if m(rf"{LIT}\s+{DOWN}"):
        return "brightness down"
    if x := m(rf"{LIT}\s+(?P<n>{_LEVEL})\s*(?:%|percent)?(?:\s+{IN})?\s+{DO}"):
        return "full brightness" if x["n"].lower() == "full" else f"set brightness to {n}" if (n := int(_LEVELS.get(x["n"].lower(), x["n"]))) <= 100 else None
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
    if x := m(rf"(?:is|iss|ye|yeh|aa)\s+(?P<p>page|site|website|article)\s+(?:{IN}|ka|ki|ke|na|nu)\s+(?:(?P<k>price|kimat|keemat|daam|bhaav|bhav|phone\s+number|mobile\s+number|number|e-?mail|address|pata|sarnamu|date|author|title)\s+(?:kya\s+(?:hai|he|likh[ai]\s+hai)|kitn[ai]\s+hai|batao|bata\s*do|dikhao|dikha\s*do|shu\s+chhe|{FIND}|nikalo)|(?P<b>\S.*?)\s+(?:ke\s+baare\s+mein|ke\s+bare\s+me|vishe)\s+(?:kya\s+(?:hai|likha\s+hai|bola\s+hai)|shu\s+(?:chhe|lakhyu\s+chhe)))"):
        page, k = x["p"].lower(), (x["k"] or "").lower()
        if x["b"]:
            return f"what does this {page} say about {own(x, 'b')}"
        k = "price" if re.match(r"kimat|keemat|daam|bha", k) else "address" if k in ("pata", "sarnamu") else re.sub(r"\s+", " ", k)
        return f"what's the title of this {page}" if k == "title" else f"what's the {k} on this {page}"
    if x := m(rf"(?:ise|isko|is|ye|yeh|use|usko|text\s+ko|is\s+text\s+ko|aa|aane)\s+(?P<x>bold|italic|underline)\s+{DO}"):
        return f"make this {x['x'].lower()}"
    if x := m(rf"(?:(?P<w>notepad|word)\s+(?:{IN})\s+)?(?:aa?j\s+k[ia]|aaj\s?ni|today'?s)\s+(?:date|tarikh|taarikh)\s+(?:likho|likh\s*do|likh\s*de|lakho|lakhi\s*do|type\s+{DO}|daa?lo|daa?l\s*do)"):
        return "write today's date" + (f" in {x['w'].lower()}" if x["w"] else "")
    if x := m(rf"(?:(?P<d>(?:aa?j\s+k[ia]|aaj\s?ni|today'?s)\s+(?:date|tarikh|taarikh))|(?P<t>(?:abhi\s+ka\s+|atyar\s?no\s+)?(?:time|samay))|(?:(?:mer[aei]|mar[aiou])\s+)?(?P<p>ip(?:\s+address)?|(?:pc|laptop|computer)\s+(?:ka|nu)\s+naam))\s+(?:copy|kopi)\s+{DO}"):
        return "copy " + ("today's date" if x["d"] else "the current time" if x["t"] else "my ip address" if x["p"].lower().startswith("ip") else "this pc's name")
    office = r"(?:word|excel|power\s?point)"
    if x := m(rf"(?:ek\s+)?(?:naya|nayi|nay[aei]|nav[aiu]|blank|khaa?li)\s+(?P<x>{office}(?:\s+(?:document|doc|file|sheet|page|presentation))?|presentation|document|spreadsheet)(?:\s+(?:ko|ne))?\s+(?:{OPEN}|{START})"):
        return f"open a new {x['x'].lower()}" + (" document" if re.fullmatch(office, x["x"], re.I) else "")
    if x := m(rf"(?:(?:ise|isko|is|ye|yeh|use|usko|aa|aane|jo\s+copy\s+kiya(?:\s+(?:hai|tha))?)\s+)?(?P<n>nay[aei]\s+)?(?P<x>{office})(?:\s+(?:document|file))?\s+(?:{IN})\s+paste\s+{DO}"):
        return f"paste it in {'a new ' if x['n'] else ''}{x['x'].lower()}" + (" document" if x["n"] else "")
    if x := m(rf"(?:ek\s+)?(?:screen\s?shot|ss)\s+(?:leke|le\s?ke|le\s?kar|lekar|lai\s?ne)\s+(?P<x>{office})(?:\s+(?:document|file))?\s+(?:{IN})\s+(?:paste\s+{DO}|daa?lo|daa?l\s*do|lagao|laga\s*do)"):
        return f"take a screenshot and paste it in {x['x'].lower()}"
    # (2026-12-30, third round: "brave mein youtube kholo" looked for an app of that name, "enter dabao" typed the word "dabao")
    if (x := m(rf"(?P<b>{_BROWSER})\s+{IN}\s+(?P<x>\S.*?)(?:\s+ko)?\s+{OPEN}") or m(rf"(?P<x>\S.*?)(?:\s+ko)?\s+(?P<b>{_BROWSER})\s+{IN}\s+{OPEN}")) and (n := name(x["x"])) and (re.fullmatch(SITES, n, re.I) or _APPS.fullmatch(n) or re.fullmatch(r"\S+\.\w{2,6}", n)):
        return f"open {n} in {x['b']}"
    if x := m(rf"(?:(?P<n>{_N})\s+(?:baar|vaar|vakhat)\s+)?(?P<k>{_KEYS})(?:\s+(?:key|button))?(?:\s+(?:ko|ne))?(?:\s+(?P<n2>{_N})\s+(?:baar|vaar|vakhat))?\s+{PRESS}"):
        n = x["n"] or x["n2"]
        n = int(n) if n and n.isdigit() else _NUM[n.lower()] if n else 1
        return f"press {x['k'].lower()}" + (f" {n} times" if n > 1 else "")
    if x := m(rf"sab(?:\s?kuch)?\s+(?:ko\s+)?select\s+(?:{DO}|(?P<c>kar\s?ke|karke|karine)\s+copy\s+{DO})"):
        return "select everything and copy it" if x["c"] else "select everything"
    if m(rf"sab(?:\s?kuch)?\s+copy\s+{DO}"):
        return "copy everything"
    if (x := m(rf"(?P<n>{_N})\s+(?:gaa?n[aei]|songs?|geet)\s+(?:aage\s+(?:{UP}|{DO}|jao)|skip\s+{DO})")) and 1 < (n := int(x["n"]) if x["n"].isdigit() else _NUM[x["n"].lower()]) <= 5:
        return f"skip {n} songs"
    if (x := m(r"(?P<x>\S.*?)\s+(?:hang|freeze|stuck)\s+(?:ho\s+(?:gaya|gayi|raha|rahi|gayu)|hai|hain|chhe)(?:\s+(?:hai|hain|chhe))?|(?P<y>\S.*?)\s+(?:atak|latak|ataki)\s+(?:gaya|gayi|gayu)(?:\s+(?:hai|chhe))?")) and (n := name(x["x"] or x["y"])) and _APPS.fullmatch(n):
        return f"{n} is stuck"
    if (x := m(rf"(?P<x>\S.*?)(?:\s+(?:ko|ne))?\s+(?:zabardasti|jabardasti|force)\s+(?:se\s+)?{CLOSE}")) and (n := name(x["x"])):
        return f"force close {n}"
    if (x := m(rf"(?P<x>\S.*?)\s+(?:ko\s+)?(?:chhod|chod|choD)\s*(?:ke|kar|kr|ine)\s+(?:baa?ki\s+)?(?:sab|saa?re\s+apps?|badhu)(?:\s?kuch)?\s+{CLOSE}")) and (n := name(x["x"])) and _APPS.fullmatch(n):
        return f"close all apps except {n}"
    if (x := m(r"(?:(?:mujhe|mereko|mane)\s+)?(?P<x>\S.*?)\s+(?:chahiye|chaiye|joiye(?:\s+chhe)?)")) and (n := name(x["x"])) and (_APPS.fullmatch(n) or re.fullmatch(SITES, n, re.I)):
        return f"open {n}"
    if (x := m(r"(?P<x>\S+)\s+(?:dikhao|dikha\s*do|batavo)")) and re.fullmatch(SITES, x["x"], re.I) and x["x"].lower() not in ("maps", "gmail"):
        return f"open {x['x']}"
    if (x := m(rf"(?P<x>\S.*?)\s+(?:ka|ki|ke|no|nu)\s+(?:raa?sta|rasto|route)\s+(?:dikhao|dikha\s*do|batao|bata\s*do|batavo)|(?P<y>\S.*?)\s+(?:kaise|kevi\s+rite)\s+(?:jaa?u[mn]?|jaa?ye|jaana\s+hai|javu|pahunchu|pahuche)")) and (n := name(x["x"] or x["y"])) and not re.search(r"\b(?:aage|upar|neeche|niche|wapas|page|folder|this|settings?)\b", n, re.I):
        return f"directions to {n}"
    if (x := m(rf"(?P<a>\S+)\s+(?:ko\s+)?left(?:\s+side)?\s+(?:mein|me|pe|par|ma)\s+(?:aur|ane|and)\s+(?P<b>\S+)\s+(?:ko\s+)?right(?:\s+side)?\s+(?:mein|me|pe|par|ma)\s+(?:{DO}|rakho|rakh\s*do|lagao|laga\s*do|{OPEN})")) and _APPS.fullmatch(x["a"]) and _APPS.fullmatch(x["b"]):
        return f"put {x['a']} on the left and {x['b']} on the right"
    if x := m(rf"(?:(?:ye|yeh|is|aa)\s+(?:window|app)|(?P<all>sab(?:\s?kuch)?|saa?ri\s+windows?|badhu))(?:\s+(?:ko|ne))?\s+(?:chh?upao|chh?upa\s*do|chhupavo|hide\s+{DO})"):
        return "minimize everything" if x["all"] else "minimize this window"
    if m(rf"(?:(?:mera|meri|mari|maro|ek)\s+)?camera\s+(?:se|thi)\s+(?:(?:mera|meri|mari|maro|ek)\s+)?(?:photo|pic|picture|selfie|tasveer)\s+{TAKE}"):
        return "take a picture with my camera"
    if m(r"aaj\s+(?:ke|ka|ki|na|nu)\s+(?:saa?re\s+)?downloads?\s+(?:dikhao|dikha\s*do|batao|bata\s*do|batavo)"):
        return "show me today's downloads"
    if x := m(r"(?:tum\s+|aap\s+)?(?:meri|mari|maari)\s+(?:awaaz|awaz|aawaz|avaaz|awaj|avaj)\s+(?:ko\s+|ne\s+)?(?:(?P<f>bhool\s+ja(?:o|iye)?|bhula?\s+do|bhuli\s+ja(?:o)?)|(?:phir\s+se\s+|fari\s+(?:thi\s+)?|achhe\s+se\s+)?"
              r"(?:seekho|sikho|seekh\s+lo|sikh\s+lo|pehchano|pehchaan\s+lo|pehchan\s+lo|yaad\s+(?:rakho|kar\s+lo|karo|rakhjo)|shikho|shikhi\s+lo|olakho|olkho))"):
        return "forget my voice" if x["f"] else "learn my voice"
    if m(rf"(?:awaaz|aawaz|avaaz|awaj|avaj|volume|sound)\s+(?:bilkul|puri|poori|ek\s?dum|sav)\s+{CLOSE}"):
        return "mute"
    # (2026-12-30, second round: "right wale tabs band karo" closed an app called "right wale tabs", "gaana 1.5 speed pe chalao" looked for a song of that name)
    if x := m(rf"(?:(?P<r>right|daay?[aei]n?|jaman[aei]?)|(?P<l>left|baay?[aei]n?|dab[aei])|(?P<o>baa?ki|doosr[ei]|dusr[ei]|bija))\s+(?:(?:side|taraf)\s+)?(?:(?:wal[aei]|ke|ki|na|saa?re|sab|badha)\s+)*tabs?(?:\s+(?:ko|ne))?\s+{CLOSE}"):
        return "close the other tabs" if x["o"] else f"close the tabs on the {'right' if x['r'] else 'left'}"
    if x := m(rf"(?:(?:(?:is|ye|yeh|iss|aa)\s+(?P<this>gaa?n[aei]|song|geet)|(?P<x>\S.*?))\s+(?:ke|ka|ki|na|nu)\s+)?(?:lyrics|bol)\s+(?:dikhao|dikha\s*do|batao|bata\s*do|batavo|{OPEN}|{FIND})") if re.search(r"lyrics|gaa?n[aei]\s+k[aei]\s+bol", c, re.I) else None:
        return f"lyrics of {own(x, 'x')}" if x["x"] else "lyrics of this song"
    if x := m(rf"(?:battery|energy|power)\s+sav(?:er|ing)(?:\s+mode)?(?:\s+(?:ko|ne))?\s+(?:(?P<on>{START}|{RUN})|{CLOSE}|off\s+{DO})"):
        return f"turn {'on' if x['on'] else 'off'} battery saver"
    if m(r"(?:(?:aas\s?paas\s+ke|saa?re|available)\s+)?wi-?\s?fi\s+(?:ke\s+)?networks?\s+(?:dikhao|dikha\s*do|batao|bata\s*do|batavo)"):
        return "show me the wifi networks"
    if m(rf"(?:ye|yeh|is|aa|same|yahi)\s+(?:page|tab)(?:\s+(?:ko|ne))?\s+(?:do?bara|dubara|(?:ph|f)ir\s?se|ek\s+aur\s+baar|fari(?:\s?thi)?)\s+{OPEN}"):
        return "open this page again"
    docs = r"(?:pdfs?|word|excel|power\s?point|zip)(?:\s+(?:files?|sheets?|documents?))?"
    if (x := m(rf"(?:mer[aei]|mar[aei]|mari|apn[aei])?\s*(?:saa?r[aei]|sab|badh[aei])?\s*(?P<k>{docs})\s+(?:{SHOW}|{FIND})")) and re.match(r"\s*(?:mer|mar|apn|saa?r|sab|badh)", c, re.I) and re.search(r"files|sheets|documents|pdfs|saa?r|sab\s|badh", c, re.I):
        k = re.sub(r"\s+", " ", x["k"].lower())
        return "find my " + {"pdf": "PDF files", "word": "word documents", "exc": "excel sheets", "pow": "presentations", "zip": "zip files"}[k[:3] if k[:4] != "word" else "word"]
    if x := m(rf"(?:mer[aei]\s+|mar[ai]\s+)?(?:sab\s?se\s+ba?d[iaeou]+|sauthi\s+mot[iae])\s+(?P<k>files|videos|photos|pdfs)\s+(?:(?:kaun\s?si|kon\s?si|kaunsa|kai)(?:\s+(?:hai|hain|chhe))?|{SHOW}|{FIND})"):
        return f"what are my biggest {x['k'].lower().rstrip('s')}s"
    if x := m(rf"(?:{MY}(?P<f>downloads?|documents?|desktop|pictures?|videos?)(?:\s+folder)?(?:\s+{IN}|_ma)\s+)?{MY}(?:(?P<n>\d+(?:\.\d+)?|ek)\s*(?P<u>kb|mb|gb|tb)\s*(?:\s(?:se|thi)|_thi)\s+(?:(?:zyada|jyada|vadhare)\s+)?)?(?:big|bad[iae]|mot[iaou]|bhari)\s+(?P<k>files?|videos?|photos?|pdfs?)\s+(?:{SHOW}|{FIND}|(?:kaun\s*si|kaunsi|kai)(?:\s+(?:hai|hain|he|chhe|che))?)"):
        return f"find {'files' if x['n'] else 'big files'}".replace("files", x["k"].lower().rstrip("s") + "s") + (f" bigger than {'1' if x['n'] == 'ek' else x['n']} {x['u'].lower()}" if x["n"] else "") + (f" in my {x['f'].lower()}" if x["f"] else "")
    if x := m(rf"(?:mer[aei]\s+|mar[ai]\s+)?(?P<x>photos?|pictures?|videos?|music|screenshots?)\s+(?:wala|vala|walo|valu)\s+folder\s+(?:{OPEN}|{SHOW})"):
        return f"open my {x['x'].lower().rstrip('s') + ('' if x['x'].lower() == 'music' else 's')} folder"
    if m(rf"(?:main\s+|mai\s+|hu\s+)?jis\s+(?:file|document)\s+(?:pe|par|per|mein)\s+(?:main\s+)?kaam\s+kar\s+(?:raha|rahi)\s+(?:tha|thi)(?:\s+(?:wo|woh|use|vo))?\s+{OPEN}"):
        return "open the file i was working on"
    # "Asha ko WhatsApp pe hi bhejo" (2026-12-30): WhatsApp opened with those words (router.whatsapp_text)
    wa = r"whats\s?app(?:_ma|\s+(?:pe|par|per|pr|mein|me|main|ma|upar|se))"
    who = r"(?P<n>(?!(?:mujhe|muje|mane|use|usko|ise|isko|sab|sabko|message|photo|file|hi)\b)[^\W\d]\w*(?:\s+(?!(?:ko|ne|whats\s?app)\b)[^\W\d]\w*){0,2})\s+(?:ko|ne)"
    if x := m(rf"(?:{who}\s+{wa}|{wa}\s+{who.replace('?P<n>', '?P<n2>')})\s+(?:(?:message\s+)?(?:bol(?:o|\s*do|\s*de|na|jo)|bata(?:o|\s*do|\s*de|na)|keh(?:\s*do|\s*de|na)|kaho|kahi\s+(?:do|de)|kahejo|likho|lakho|(?:message|msg)\s+(?:{DO}|{send}))\s+(?:ki|ke|k)\s+(?P<m>\S.*)|(?P<m2>\S.*?)\s+(?:(?:ka\s+)?(?:message|msg)\s+)?(?:likh\s*(?:ke|kar)\s+)?{send})"):
        words_ = own(x, "m") if x["m"] else own(x, "m2")
        if not re.fullmatch(r"(?:ek\s+)?(?:message|msg|photos?|pictures?|video|file|pdf|document|screenshot|location|link|ye|yeh|ise|isko|wo|aa)(?:\s.*)?|.*\b(?:file|pdf|photo|video|document|screenshot|location)", words_, re.I):
            return f"tell {own(x, 'n' if x['n'] else 'n2')} on whatsapp that {words_}"
    # "meri last photo Asha ko WhatsApp pe bhejo", "Asha ko WhatsApp pe meri last photo bhejo"
    thing = r"(?:mer[aeiy]\s+|meri\s+|mar[aiou]\s+|apn[aei]\s+)?(?:(?P<l>last|latest|aakhri|akhri|chhell[aiou])\s+(?P<k>photo|picture|screenshot|video|pdf|file|download)|(?P<t>ye|yeh|is|aa)\s+(?P<k2>photo|picture|video|file|pdf|document))"
    if x := next((y for f in (rf"{thing}\s+{who}\s+{wa}", rf"{who}\s+{wa}\s+{thing}", rf"{wa}\s+{who}\s+{thing}") if (y := m(rf"{f}\s+{send}"))), None):
        return f"send {'my last ' + x['k'] if x['k'] else 'this ' + x['k2']} to {own(x, 'n')} on whatsapp"
    # (2026-12-30, from the phone: "download ho gaya kya" went to a rule that downloads something)
    if x := m(r"(?:kya\s+)?(?:(?:mera|meri|mere|maru|mari|maro)\s+)?(?:pc|laptop|computer)\s+(?:abhi\s+|hamna\s+)?(?P<s>on|chalu|chaalu|lock|locked|khula|khulu|off|band)\s+(?:hai|chhe|che)(?P<q>\s+(?:kya|ke\s+nahi|ya\s+nahi|ke\s+nathi))?"):
        if x["q"] or re.match(r"kya\s", c, re.I) or not re.match(r"off|band", x["s"], re.I):  # ("mera laptop band hai": told, not asked)
            return f"is my pc {'locked' if x['s'].lower().startswith('lock') else 'on'}"
    if m(r"(?:kya\s+)?(?:(?:mera|meri|mere|maru|mari|maro|wo|vo)\s+)?download\s+(?:(?:poora|pura|khatam|complete|finish|done)\s+)?(?:ho\s+(?:gaya|gayi|gaye|chuka)|hua|thai\s+gay[uio]|thayu)(?:\s+(?:hai|chhe|che))?(?:\s+(?:kya|ke\s+nahi|ya\s+nahi|ke\s+nathi))?"):
        return "did my download finish"
    if m(r"(?:kya\s+)?(?:(?:abhi|kuch|kuchh)\s+)*(?:kya\s+)?download\s+(?:ho\s+(?:raha|rahi|rahe)\s+(?:hai|hain)|thai\s+rahyu\s+(?:chhe|che))(?:\s+kya)?"):
        return "what is downloading"
    if m(rf"(?:(?:mere|mera|mara|maru|is)\s+)?(?:(?:pc|laptop|computer)\s+(?:ka|ki|no|nu|ni)\s+)?(?:ek\s+)?(?:screen\s?shot|ss)\s+{to}?(?:{send}|de\s?do|do|aapo)"):
        return "send me a screenshot"
    if m(rf"(?:(?:apna|tera|tumhara|ye|yeh|wo|vo|taro|tamaro|aa)\s+)(?:jawab|jawaab|javab|answer|uttar)\s+(?:ko\s+)?{to}{send}"):
        return "send your answer to my phone"
    if x := m(rf"(?:ise|isko|isse|ye|yeh|wo|aa|aane|ene|(?:apna|tera|ye|aa)\s+(?:jawab|javab|answer))\s+(?:ko\s+)?(?:ek\s+)?(?:nay[aei]\s+)?(?P<k>word|excel|pdf|document)\s*(?:document|file|sheet)?\s+(?:mein|me|ma)\s+(?:daal|dal|likh|nakh|naakh|save|convert)\s*(?:{DO}|do|o|i\s+do)"):
        return "put that in " + {"word": "a word document", "excel": "an excel sheet", "pdf": "a pdf", "document": "a document"}[x["k"].lower()]
    # (2026-12-30, fourth round: "video tez chalao" looked for a song called "video tez")
    film = r"(?:(?:is|ye|yeh|us|aa)\s+)?(?:video|movie|clip|lecture)(?:\s+(?:ko|ne))?"
    if x := m(rf"{film}\s+(?:thod[aie]\s+)?(?:(?P<up>te[zj](?:\s?[iy]\s?se)?|jaldi|jhadap(?:thi)?|fast)|(?:dheere|dhire|dheeme|slow)(?:\s+(?:dheere|dhire|se))?)\s+(?:{RUN}|{PLAY}|{DO})"):
        return f"play the video {'faster' if x['up'] else 'slower'}"
    if m(rf"(?:{film}|(?:ye|yeh|is|aa)\s+gaa?n[aei](?:\s+ko)?)\s+(?:(?:fir\s?se|phir\s?se|wapas|vapas|do?bara|dubara)\s+)?(?:shuru|shuruaat|start|starting|pehle)\s+(?:se|thi)\s+(?:{RUN}|{PLAY}|{START}|lagao|laga\s*do)"):
        return "play the video from the start"
    if m(rf"{film}\s+(?:chh?oti|nani|mini|small)\s+(?:window|screen)\s+{IN}\s+(?:{DO}|{RUN}|{PLAY}|rakho|daa?lo|le\s?jao)|mini\s?player\s+(?:{START}|{OPEN})"):
        return "put the video in a small window"
    if m(rf"(?:(?:video|is\s+video)\s+(?:ke|ki|na)\s+)?comments?\s+(?:{SHOW}|{IN}\s+jao)"):
        return "show me the comments"
    if m(rf"(?:(?:ye|yeh|is|aa)\s+)?ads?(?:\s+(?:ko|ne))?\s+(?:skip\s+{DO}|hatao|hata\s*do)"):
        return "skip the ad"
    if m(rf"(?:jo\s+)?(?:(?:tab|page)\s+(?:maine\s+)?(?:abhi\s+)?band\s+(?:kiya|kari|ki)(?:\s+(?:tha|thi|hai))?(?:\s+(?:wo|woh|use|vo))?|(?:band|bandh)\s+(?:ki[yi]?a?|kare?lo|karel)\s*(?:hua|hui)?\s+(?:tab|page))\s+(?:(?:wapas|vapas|fir\s?se|phir\s?se|do?bara|pachho|pachhu)\s+)?{OPEN}"):
        return "reopen the closed tab"
    if x := m(rf"(?:wapas|vapas|back)\s+(?P<x>google|results?)\s+(?:{IN}\s+)?(?:jao|chalo|{DO})|(?P<y>google|results?)\s+{IN}\s+(?:wapas|vapas|back)\s+(?:jao|chalo)"):
        return "go back to " + ("Google" if (x["x"] or x["y"]).lower() == "google" else "the results")
    if m(rf"(?:pichh?le|pehle\s+wa?le|previous|last)\s+page\s+{IN}\s+(?:wapas\s+)?(?:jao|chalo|le\s?chalo)"):
        return "go back"
    if x := m(rf"(?:ye|yeh|is|aa)\s+(?P<p>page|article|website|site)\s+(?:(?:ko|ka|ki|ne|nu|no)\s+)?(?:(?P<n>{_N})\s+(?P<k>points?|lines?|sentences?)\s+{IN}\s+(?:batao|bata\s*do|batavo|samjhao|samjha\s*do|likho|summari[sz]e\s+{DO})|(?:summary|saar)\s+(?:do|de\s*do|batao|bata\s*do|batavo|aapo))"):
        n = x["n"] and (int(x["n"]) if x["n"].isdigit() else _NUM[x["n"].lower()])
        return f"summarize this {x['p'].lower()}" + (f" in {n} {x['k'].lower().rstrip('s')}{'s' * (n > 1)}" if n else "")
    if m(r"(?:ye|yeh|aa)(?:\s+(?:article|page|post))?\s+(?:kab|kyare)\s+(?:publish|likha|post|lakhayu)\s*(?:hu[aie]|gaya|kiya\s+gaya|thayu)?(?:\s+(?:tha|thi|hai|hatu))?"):
        return "when was this published"
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<x>[\w-]+(?:\s[\w-]+){0,3}\.\w{2,5})\s+(?:(?:maine|humne|me|ame)\s+)?(?:kab|kyare)\s+download\s+(?:ki(?:ya|ye|yi)?|kari|karyu|karyo|kari\s+hati)(?:\s+(?:hai|he|tha|thi|hatu|hati|chhe))?"):
        return f"when did I download {own(x, 'x')}"
    if x := m(r"(?:(?:maine|humne|me|ame)\s+)?(?P<x>[\w-]+(?:\s[\w-]+){0,3}\.\w{2,5})\s+(?:(?:maine|humne|me|ame)\s+)?(?:(?:last\s+(?:time\s+)?|aakhri\s+baar\s+|chhelle\s+)?(?:kab|kyare)\s+(?:(?:khol[aie]|kholi|kholyu|dekh[aie]|joyu)|open\s+(?:ki(?:ya|ye|yi)?|kari|karyu|karyo))|(?P<w>kis\s*ne|kone)\s+bana(?:ya|yi|vyu|vi)|(?P<c>kahan?\s+se|kya\s*thi)\s+(?:aa?y[aiu]|aavyu|aavi))(?:\s+(?:hai|he|tha|thi|hatu|hati|chhe))?"):
        return f"who made {own(x, 'x')}" if x["w"] else f"where did {own(x, 'x')} come from" if x["c"] else f"when did I last open {own(x, 'x')}"
    if x := m(rf"(?P<x>\S.*?)\s+{OPEN}\s+(?:nay[aei]|nav[aiu])\s+tab\s+{IN}"):  # ("google kholo naye tab mein": the place said last)
        return f"open {name(x['x']) or x['x']} in a new tab"
    if x := m(rf"(?:(?:gaa?n[aei]|video|song|movie|is|ise|isko|ye|yeh)(?:\s+ko)?\s+)?(?:(?P<n>\d(?:\.\d+)?)\s*(?:x(?:\s+speed)?|speed)|(?P<norm>normal)\s+speed)\s+{IN}\s+(?:{PLAY}|{RUN}|{DO})"):
        return "play at normal speed" if x["norm"] else f"play at {x['n']}x speed"
    if x := m(rf"(?:thoda\s+)?aur\s+(?P<d>neeche|niche|upar)(?:\s+(?:(?:scroll\s+)?{DO}|jao|chalo))?"):
        return "scroll up" if x["d"].lower() == "upar" else "scroll down"
    if x := m(rf"page\s+(?:ke|ki|ka|na)\s+(?:(?P<t>upar|top|shuru(?:aat)?)|end|niche|neeche|last|aakhir|ant)(?:\s+(?:mein|me|pe|par|tak|ma))?\s+(?:jao|chalo|scroll\s+{DO})|(?:ek\s?dum|sabse|sab\s+se)\s+(?:(?P<u>upar)|niche|neeche)\s+(?:jao|chalo|scroll\s+{DO})"):
        return f"scroll to the {'top' if x['t'] or x['u'] else 'bottom'}"
    if (x := m(rf"(?P<x>\S.*?)(?:\s+ko)?\s+full\s?screen\s+(?:mein\s+|me\s+|pe\s+)?{DO}")) and (n := name(x["x"])) and (n.lower() in ("video", "movie") or _APPS.fullmatch(n)):
        return f"make the {n.lower()} full screen" if n.lower() in ("video", "movie") else f"make {n} full screen"
    if x := m(rf"(?P<a>wi-?\s?fi|bluetooth)\s+(?:aur|ane|and|or)\s+(?P<b>wi-?\s?fi|bluetooth)(?:\s+(?:dono|bey|ko|ne))*\s+(?:(?P<on>{START})|{CLOSE}|off\s+{DO})"):
        return f"turn {'on' if x['on'] else 'off'} {x['a']} and {x['b']}"
    if x := m(rf"(?:(?:awaaz|aawaz|avaaz|awaj|avaj|volume|sound)\s+(?:aur|ane|and|or)\s+brightness|brightness\s+(?:aur|ane|and|or)\s+(?:awaaz|aawaz|avaaz|awaj|avaj|volume|sound))(?:\s+(?:dono|bey))?\s+(?:(?P<u>{UP})|{DOWN})"):
        return f"turn {'up' if x['u'] else 'down'} the volume and the brightness"
    if x := m(r"(?:(?:ek|naya|navi|nayi)\s+)?note\s+(?:likho|likh\s*(?:do|lo)|banao|bana\s*(?:do|lo)|lakho|lakhi\s+(?:do|lo))(?:\s+(?:(?:ki|ke)\s+)?(?P<x>\S.*))?"):
        return f"make a note that {own(x, 'x')}" if x["x"] else "write a note"  # (alone it had typed the word "note" into the window in front)
    # (2026-12-30: "screen band karo" closed an app called "screen", "teen tab kholo" opened one called "teen tab")
    if m(rf"(?:(?:laptop|computer|pc)\s+(?:ki|ka|ni|nu)\s+)?(?:(?:meri|mari|ye|yeh)\s+)?(?:screen|display|monitor)(?:\s+(?:ko|ne))?\s+(?:{CLOSE}|off\s+{DO})"):
        return "turn off the screen"
    if m(rf"(?:(?:meri|mari|is|aa)\s+)?screen\s+{IN}\s+(?:abhi\s+)?(?:kya|shu|shun)(?:\s+(?:kya|chal\s+raha|dikh\s+raha|dikhta|likha))?(?:\s+(?:hai|he|h|chhe|che))?"):
        return "what's on my screen"
    if m(rf"(?:(?:ye|yeh|aa)\s+)?(?:kaun\s?s[ia]|kai)\s+(?:web\s?site|site)\s+(?:hai|he|h|chhe|che)|(?:main?|hu)\s+(?:kaun\s?s[ia]|kai)\s+(?:web\s?site|site)\s+{IN}\s+(?:hu|hun|hoon|chhu|chu)"):
        return "what website am I on"
    if x := m(rf"(?:(?:awaaz|aawaz|avaaz|awaj|avaj|volume|sound)\s+(?:bahut|bohot|kaafi|bau|ghano|ghani)\s+(?:(?P<l>zyada|jyada|tez|vadhare)|kam|dheemi|dhimi|ochho|ochhi)|(?P<s>screen)\s+(?:bahut|bohot|kaafi|bau)\s+(?:(?P<b>bright|tez)|dim|dark|kam))\s+(?:hai|he|h|chhe|che)"):
        return f"my screen is too {'bright' if x['b'] else 'dim'}" if x["s"] else f"it's too {'loud' if x['l'] else 'quiet'}"
    if (x := m(rf"(?:(?:video|gaan[ae]|song|movie)(?:\s+(?:ko|ne))?\s+)?(?P<t>\S.*?)\s+(?:(?P<a>aage|aagal|agal)|peeche|piche|pichhe|pachhal|pachal)\s+(?:{DO}|jao|le\s*(?:jao|chalo)|lo|{RUN})")) and (d := DUR.fullmatch(x["t"].strip())):
        return f"{'skip ahead' if x['a'] else 'go back'} {_lasts(d)}"
    if (x := m(rf"(?P<n>{_N})\s+(?:(?:naye|naya|nava|new)\s+)?tabs?\s+(?:{OPEN}|{START}|banao)")) and 1 <= (n := int(x["n"]) if x["n"].isdigit() else _NUM[x["n"].lower()]) <= 5:
        return f"open {n} tabs" if n > 1 else "open a new tab"
    if x := m(rf"(?P<o>pehl[aie]|pahl[aie]|pehlu|teesr[aie]|tisr[aie]|triju|chauth[aie]|chothu)\s+(?:wal[aie]\s+)?(?P<k>video|link|result)\s+(?:{PLAY}|{RUN}|{OPEN})"):
        return f"{'play' if x['k'].lower() == 'video' else 'open'} the {'first' if x['o'][0].lower() == 'p' else 'third' if x['o'][0].lower() == 't' else 'fourth'} {x['k'].lower()}"
    if x := m(rf"(?:(?:video|is)\s+(?:ke|ka|na|{IN})\s+)?(?:subtitles?|captions?)\s+(?:(?P<on>{START}|{RUN}|dikhao|dikha\s*do)|{CLOSE}|off\s+{DO})"):
        return f"turn {'on' if x['on'] else 'off'} captions"
    if (x := m(rf"(?P<x>\S.*?)\s+(?:pe|par|per|mein|ma)\s+(?:jao|chalo|jav|javo)")) and (n := name(x["x"])) and (_APPS.fullmatch(n) or re.fullmatch(SITES, n, re.I) or re.fullmatch(r"downloads?|documents?|desktop|pictures|recycle\s+bin", n, re.I)):
        return f"go to {n}"
    if m(rf"(?:wapas|vapas|peeche|piche|pachha|back)\s+(?:jao|chalo|{DO})"):
        return "go back"
    if x := m(rf"(?:(?P<b>{_BROWSER})\s+{IN}\s+(?:ek\s+)?(?:naya|nayi|nai|nav[iuo]|new)\s+tab|(?:ek\s+)?(?:naya|nayi|nai|nav[iuo]|new)\s+tab\s+(?P<b2>{_BROWSER})\s+{IN})\s+(?:{OPEN}|{START}|banao)"):  # (it opened a program called "brave mein naya tab")
        return f"open a new tab in {(x['b'] or x['b2']).lower()}"
    if m(rf"(?:sab|sabhi|saa?r[ei]|badh[aei])\s+(?:ke\s+)?tabs?(?:\s+(?:ko|ne))?\s+{CLOSE}"):
        return None  # (not a tab called "sab"; "close all tabs" is the agent's in English too)
    if m(rf"(?:baa?ki|doosr[ei]|dusr[ei]|bij[aei])\s+(?:(?:ke|ki|na|ni|saa?r[ei]|sab|sabhi|badh[aei])\s+)*(?:windows?|apps?)(?:\s+(?:ko|ne))?\s+{CLOSE}"):
        return "close all the other windows"
    if m(rf"(?:mer[aie]\s+|mar[aiu]\s+)?desktop\s+(?:dikhao|dikha\s*do|batavo)"):
        return "show the desktop"
    if m(rf"(?:ek\s+)?(?:naya|nayi|nai|nav[iuo]|new)\s+tab\s+(?:{OPEN}|{START}|banao)"):
        return "open a new tab"
    if x := m(rf"(?:(?:ye|yeh|is)\s+)?(?P<w>window|tab)(?:\s+ko)?\s+{CLOSE}"):
        return f"close the {x['w'].lower()}"
    if m(rf"(?:window|khidki)\s+(?:ko\s+)?(?:chh?oti|minimize|minimise|nani)\s+{DO}"):
        return "minimize the window"
    if m(rf"(?:window|khidki)\s+(?:ko\s+)?(?:badi|maximize|maximise|full\s*screen|moti)\s+{DO}"):
        return "maximize the window"
    # this PC's power (each still asks as it always does, but the lock)
    if m(rf"(?:(?:{PC}|(?:meri\s+|mari\s+)?screen(?:\s+ko)?)\s+)?lock\s+{DO}"):
        return "lock my PC"
    if m(rf"{PC}\s+(?:(?:band|bandh|shut\s?down|off)\s+{DO})|shut\s?down\s+{DO}"):
        return "shut down my computer"
    if m(rf"(?:{PC}\s+)?(?:restart|reboot)\s+{DO}|{PC}\s+(?:fir\s?se|phir\s?se|do?bara|dubara)\s+{START}"):
        return "restart my computer"
    if m(rf"{PC}\s+(?:ko\s+)?hibernate\s+(?:(?:mode\s+)?(?:mein\s+|pe\s+|par\s+)?(?:daalo|dalo|{DO}))"):  # (2026-12-30, the word they use from the phone)
        return "hibernate the computer"
    if m(rf"{PC}\s+(?:sula{AUX}|(?:ko\s+)?sleep\s+(?:mein\s+|pe\s+|par\s+)?(?:daalo|dalo|{DO}))"):
        return "put the PC to sleep"
    if x := m(rf"{PC}\s+(?:last\s+(?:time\s+)?|aakhri\s+baar\s+|chhelle\s+)?(?:(?P<long>kitn[ei]\s+(?:der|ghante|time)(?:\s+(?:tak|ke\s+liye))?|ketlo\s+(?:time|samay))|kab|kyare)\s+(?:so(?:ya|yi|yu)|sutu|sleep\s+(?:hua|hui|mein\s+gaya|me\s+gaya|thayu|thyu)|ja(?:ga|gi|gyu)|uth[ai])(?:\s+(?:tha|thi|hatu))?"):
        return "how long did my pc sleep" if x["long"] else "when did my pc last sleep"
    if x := m(rf"(?:(?P<d>aaj|kal|aaje|gai\s?kale)\s+)?{PC}\s+(?:(?P<e>aaj|kal|aaje|gai\s?kale)\s+)?(?:kitn[ei]\s+(?:der|ghante|time)(?:\s+(?:tak|ke\s+liye))?|ketl[ao]\s+(?:time|samay|kalak))\s+(?:chal[ai]|chalu|chaly[uo]|on)(?:\s+(?:hai|tha|thi|raha|rahi|hatu|rahyu|rha))*"):
        d = (x["d"] or x["e"] or "").lower()
        return f"how long was my pc on {'yesterday' if d in ('kal', 'gaikale', 'gai kale') else 'today'}" if d else None
    if x := m(r"(?P<x>[\w+-]+(?:\s[\w+-]+){0,2}?)(?:\s+app)?\s+(?:kahaa?n?|kidhar)\s+(?:pe\s+|par\s+)?install(?:ed)?(?:\s+(?:hai|he|hua\s+hai|kiya\s+hai))?"):  # ("kya install hai": what, not where)
        return f"where is {own(x, 'x')} installed"
    # the owner's own lists (router._LIST): "shopping list mein doodh add karo", "meri to-do list dikhao"
    lst = r"(?:(?:mer[aei]|mar[aiu]|apn[aei])\s+)?(?P<l>shopping|grocery|to[\s-]?do|packing|wish|reading|watch|gift|guest)\s*-?list"
    if x := m(rf"{lst}\s+(?:dikhao|dikha\s*do|batao|bata\s*do|batavo|sunao|suna\s*do|padho|padh\s*do|vancho|{OPEN})|{lst.replace('<l>', '<l2>')}(?:\s+{IN}|_ma)\s+(?:(?:kya\s+)?kya(?:\s+kya)?|shu(?:\s+shu)?)(?:\s+(?:hai|he|chhe|che))?"):
        return f"what's on my {x['l'] or x['l2']} list"
    inn = rf"(?:\s+{IN}(?:\s+(?:se|thi))?|\s+(?:se|mathi)|_ma(?:thi)?)"
    put, off = rf"(?:add\s+{DO}|daa?l(?:o|na|\s*do|\s*dena)|jod(?:o|na|\s*do)|umer(?:o|jo|i\s+(?:do|dejo|aapo))|nakh(?:o|jo|i\s+(?:do|dejo))|{WRITE})", \
        rf"(?:hatao|hata\s*do|nikal(?:o|\s*do)|kaa?t(?:o|\s*do)|kadh(?:o|jo|i\s+nakho)|(?:remove|delete)\s+{DO})"
    l2, over = lst.replace("<l>", "<l2>"), rf"(?:\s+{IN}|_ma)\s+(?:(?:move|shift)\s+{DO}|{put})"
    if x := m(rf"{lst}\s*(?:\s(?:se|mathi)|_mathi)\s+(?P<x>\S.*?)\s+(?:(?:ko|ne)\s+)?{l2}{over}") or m(rf"(?P<x>\S.*?)\s+(?:(?:ko|ne)\s+)?{lst}\s*(?:\s(?:se|mathi)|_mathi)\s+{l2}{over}"):  # from one list to the other
        things = re.sub(r"\s+(?:aur|or|and|ane|और|અને)\s+", ", ", own(x, "x"))
        return None if _NOT.search(x["x"]) else f"move {things} from my {x['l']} list to my {x['l2']} list"
    if x := m(rf"{lst}\s+(?:(?:ko|ne)\s+)?(?:(?P<send>{to}{send})|(?:delete|clear|remove|khaa?li|saaf)\s+{DO}|hata\s*(?:o|do)|kadhi\s+nakho)"):
        return f"send my {x['l']} list to my phone" if x["send"] else f"clear my {x['l']} list"
    if m(r"(?:mer[aei]|mar[aiu]|apn[aei])\s+(?:(?:saa?r[iea]|sab|sabhi|badh[aie])\s+)?lists\s+(?:dikhao|dikha\s*do|batao|bata\s*do|batavo|sunao|suna\s*do)|(?:mer[ei]|mari|mere\s+paas|mari\s+pase)\s+(?:kitni|kaun\s*si|ketli|kai)\s+lists?(?:\s+(?:hai|hain|he|che|chhe))?"):
        return "show my lists"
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
        return f"remind me {w[0]} to {what}" if what else f"remind me {w[0]}" if re.match(r"in \d", w[0]) else None  # ("mujhe 10 minute baad yaad dilana")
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
    for said_, want_ in (("kal barish hogi kya", "will it rain tomorrow"), ("aaj Pune mein mausam kaisa hai", "what's the weather in Pune today"), ("Pune ka mausam kaisa hai", "what's the weather in Pune"),
                         ("कल बारिश होगी क्या", "will it rain tomorrow"), ("kale varsad padse", "will it rain tomorrow"), ("bahar kitni garmi hai", "how hot is it"), ("barish ho rahi hai kya", "is it raining"),
                         ("aaj ka mausam", "what's the weather today"), ("કાલે વરસાદ પડશે", "will it rain tomorrow"), ("आज का मौसम कैसा है", "what's the weather today"), ("barish wala gaana bajao", "play barish"), ("kal barish hui thi", None)):
        assert english(said_) == want_ and (not want_ or want_.startswith("play") or router.weather_step(want_)), (said_, english(said_))
    for said_, want_ in (("lease pdf mein deposit ke baare mein kya likha hai", "what does my lease pdf say"), ("last pdf ka summary do", "summarize the last pdf I downloaded"),
                         ("meri lease agreement pdf mein deposit kitna hai", "what does my lease agreement pdf say"), ("lease pdf ko hindi mein translate karo", "translate my lease pdf to hindi"),
                         ("lease pdf ma deposit ketli chhe", "what does my lease pdf say"), ("ye pdf mein kya hai", "what does this pdf say"), ("is photo ko english mein translate karo", "translate this photo to english"),
                         ("is document ka summary do", "summarize this document"), ("is pdf mein kitne pages hain", None), ("pdf kya hota hai", None)):  # (questions, no commands: router.about_file reads them)
        assert english(said_) == want_, (said_, english(said_))
    for said_, want_ in (("meri last screenshot ka naam login page rakh do", "rename my last screenshot to login page"), ("lease pdf ka naam lease 2025 kar do", "rename my lease pdf to lease 2025"), ("last photo delete karo", "delete my last photo"),
                         ("lease pdf hata do", "delete my lease pdf"), ("kal wali file kholo", "open the file I was working on yesterday")):
        assert english(said_) == want_ and router.exact(router.route(want_, [], "deepseek_harness", "Monday", "hermes")), (said_, english(said_))
    PAIRS = [
        ("speaker up karo", "volume up"), ("headphone kam karo", "volume down"), ("headphone no avaaj ochho karo", "volume down"), ("speaker kharido", None), ("mera aakhri reminder kya tha", "what was my last reminder"), ("maru chhellu reminder shu hatu", "what was my last reminder"), ("meri baat kaun sun raha hai", "who can hear me"), ("maro avaj kon sambhle che", "who can hear me"), ("downloads kahan jate hain", "where do my downloads go"),
        ("meri photos kahan jati hain", "where do my photos go"), ("mera dost kahan jata hai", None), ("gaana kaun sun raha hai", None),
        ("meri behen ka birthday yaad dilana", "remind me of my sister's birthday"), ("mere birthday se ek din pehle yaad dilana", "remind me one day before my birthday"), ("mara bhai na birthday na be divas pehla yaad karavjo", "remind me two days before my brother's birthday"), ("meri behen ka number yaad dilana", None),
        ("mere birthday mein kitne din baki hain", "how many days until my birthday"), ("mara birthday ma ketla divas baki che", "how many days until my birthday"), ("meri umar kitni hai", "how old am i"), ("uski umar kitni hai", None),
        ("mujhe Ravi naam se bulao", "call me Ravi"), ("mane Ravi naam thi bolavjo", "call me Ravi"), ("mujhe kal bulao", None), ("isko naam se bulao", None), ("kya tum meri awaaz record kar rahe ho", "do you record what i say"), ("kya tum sab sunte ho", "do you listen to everything i say"), ("tum meri baatein record karte ho", "do you record what i say"), ("meri awaaz kahan jati hai", "where does my voice go"), ("meri awaaz record karo", None),
        ("kal jo file banayi thi wo kholo", "open the file i made yesterday"), ("maine kal jo file banayi thi wo dikhao", "find the file i made yesterday"), ("aaj jo pdf banayi wo kholo", "open the pdf i made today"), ("gaikale banaveli file kholo", "open the file i made yesterday"), ("kal wali file dikhao", "find the file i had open yesterday"),
        ("aaj ki files dikhao", "which files did i open today"), ("kal ki files dikhao", "which files did i open yesterday"), ("kal jo gaana banaya tha wo bajao", None), ("kal wali baat batao", None),
        ("mere headphones connect karo", "connect my headphones"), ("headphone connect kar do", "connect my headphones"), ("mara headphones connect karo", "connect my headphones"), ("bluetooth speaker disconnect karo", "disconnect my speaker"), ("phone connect karo", None),
        ("speaker ka volume 40 karo", "set volume to 40"), ("headphone ki awaaz badhao", "volume up"), ("speaker ki awaaz kam karo", "volume down"), ("headphones ka volume kam karo", "volume down"), ("headphone ki awaaz kaisi hai", None), ("speaker ki kimat kya hai", None),
        ("monday mein naya kya hai", "what's new in you"), ("tum mein kya naya hai", "what's new in you"), ("monday ma navu shu che", "what's new in you"), ("monday ko naya kya hai", None), ("tujhme naya kya hai", "what's new in you"), ("tara ma navu shu che", "what's new in you"), ("whatsapp mein naya kya hai", None),
        ("meri shopping list Asha ko mail karo", "mail my shopping list to Asha"), ("shopping list mujhe mail kar do", "mail me my shopping list"), ("shopping list ravi@example.com pe mail karo", "mail my shopping list to ravi@example.com"),
        ("ye jawab Ravi ko mail karo", "mail your answer to Ravi"), ("mari shopping list Asha ne mail karo", "mail my shopping list to Asha"), ("मेरी शॉपिंग लिस्ट मुझे मेल करो", "mail me my shopping list"), ("price list mail karo", None),
        ("awaaz headphones pe karo", "switch the sound to my headphones"), ("awaaz speaker par kar do", "switch the sound to my speakers"), ("gaana headphones pe chalao", "play music on my headphones"), ("awaj headphone ma karo", "switch the sound to my headphones"),
        ("आवाज़ हेडफोन पर करो", "switch the sound to my headphones"),
     ("meri last download mere phone par bhejo", "send me my last download"), ("mujhe meri last photo bhejo", "send me my last photo"), ("last screenshot mere mobile pe bhej do", "send me my last screenshot"),
     ("mujhe lease pdf bhejo", "send me my lease pdf"), ("school ki pdf mere phone par bhejo", "send me my school pdf"), ("मेरी आखिरी फोटो मेरे फोन पर भेजो", "send me my last photo"), ("મારો છેલ્લો ફોટો મારા ફોન પર મોકલો", "send me my last photo"), ("mujhe Amit ka number bhejo", None),
     ("lease pdf Amit ko bhejo", None), ("screenshot lo aur mere phone par bhejo", "take a screenshot and send it to my phone"), ("mummy ko last photo bhejo", None), ("phone se mummy ko pdf bhejo", None), ("mujhe Amit ko lease pdf bhejna hai", None), ("last photo bhejo", None),
     ("bluetooth settings kholo", "open bluetooth settings"), ("wifi ki settings kholo", "open wifi settings"), ("ब्लूटूथ की सेटिंग खोलो", "open bluetooth settings"), ("wallpaper badlo", "change my wallpaper"),
     ("mera wallpaper change karo", "change my wallpaper"), ("windows update check karo", "check for windows updates"), ("agli slide", "next slide"), ("agli slide pe jao", "next slide"), ("pichli slide", "previous slide"),
     ("आगे बढ़ो", None), ("अगली स्लाइड", "next slide"), ("આગળની સ્લાઇડ", "next slide"), ("slideshow shuru karo", "start the slideshow"), ("meri last photo dikhao", "open the last photo I took"),
     ("jo photo maine abhi li wo dikhao", "open the last photo I took"), ("મારો છેલ્લો ફોટો બતાવો", "open the last photo I took"), ("mera screen record karo", "record my screen"), ("screen recording chalu karo", "record my screen"), ("pichla screenshot kholo", "open my last screenshot"), ("meri photos dikhao", "show me my photos"),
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
     ("is page pe price kya hai", "what's the price on this page"), ("is page ki keemat batao", "what's the price on this page"), ("is site pe phone number dhundo", "what's the phone number on this site"), ("is article mein battery ke baare mein kya likha hai", "what does this article say about battery"),
     ("ise bold karo", "make this bold"), ("text ko underline kar do", "make this underline"), ("aaj ki date likho", "write today's date"), ("aaj ki date copy karo", "copy today's date"), ("mera ip address copy karo", "copy my ip address"), ("time copy kar do", "copy the current time"), ("pc ka naam copy karo", "copy this pc's name"), ("notepad mein aaj ki date likh do", "write today's date in notepad"),
     ("meri pdf files dikhao", "find my PDF files"), ("mere saare excel sheets dikhao", "find my excel sheets"), ("sabse badi files kaunsi hai", "what are my biggest files"), ("1 gb se badi files dikhao", "find files bigger than 1 gb"), ("badi files dhundo", "find big files"), ("big photos dikhao", "find big photos"), ("downloads mein 500 mb se badi files dikhao", "find files bigger than 500 mb in my downloads"),
     ("500 mb thi moti files batavo", "find files bigger than 500 mb"), ("sabse bade videos dikhao", "what are my biggest videos"),
     ("photos wala folder kholo", "open my photos folder"), ("jis file pe kaam kar raha tha wo kholo", "open the file i was working on"),
     ("Asha ko whatsapp pe hi bhejo", "tell Asha on whatsapp that hi"), ("whatsapp pe Asha ko good morning bhej do", "tell Asha on whatsapp that good morning"), ("Ravi Shah ko whatsapp par bolo ki main late hu", "tell Ravi Shah on whatsapp that main late hu"),
     ("mummy ko whatsapp pe message karo ki khana ban gaya", "tell mummy on whatsapp that khana ban gaya"), ("Asha ne whatsapp ma kaal malishu mokli do", "tell Asha on whatsapp that kaal malishu"), ("whatsapp pe papa ko bata do ki main pahunch gaya", "tell papa on whatsapp that main pahunch gaya"),
     ("meri last photo Asha ko whatsapp pe bhejo", "send my last photo to Asha on whatsapp"), ("Asha ko whatsapp pe ye photo bhej do", "send this photo to Asha on whatsapp"), ("whatsapp pe Ravi Shah ko mera last screenshot bhejo", "send my last screenshot to Ravi Shah on whatsapp"),
     ("Asha ko whatsapp pe photo bhejo", None), ("Asha ko whatsapp pe message bhejo", None), ("Asha ko whatsapp pe rent file bhejo", None),
     ("mera pc on hai kya", "is my pc on"), ("kya mera laptop on hai", "is my pc on"), ("pc lock hai kya", "is my pc locked"), ("maru laptop chalu chhe", "is my pc on"), ("mera laptop band hai", None),
     ("download ho gaya kya", "did my download finish"), ("download hua kya", "did my download finish"), ("kya download ho raha hai", "what is downloading"), ("mere pc ka screenshot bhejo", "send me a screenshot"), ("mujhe screenshot bhejo", "send me a screenshot"), ("screenshot bhejo", "send me a screenshot"),
     ("mere pc pe gaana band karo", "pause the music"), ("mere laptop ka volume kam karo", "volume down"), ("laptop pe youtube kholo", "open youtube"), ("mere pc pe gaana chalao", "play music"), ("mere laptop ki screen band karo", "turn off the screen"), ("mere laptop mein virus hai", None),
     ("apna jawab mere phone pe bhejo", "send your answer to my phone"), ("ye jawab phone pe bhej do", "send your answer to my phone"), ("ise word document mein daal do", "put that in a word document"), ("isko pdf mein save karo", "put that in a pdf"),
     ("video tez chalao", "play the video faster"), ("is video ko dheere chalao", "play the video slower"), ("video shuru se chalao", "play the video from the start"), ("ye gaana phir se shuru se chalao", "play the video from the start"),
     ("video chhoti window mein karo", "put the video in a small window"), ("comments dikhao", "show me the comments"), ("ad skip karo", "skip the ad"), ("band kiya hua tab wapas kholo", "reopen the closed tab"), ("wapas google pe jao", "go back to Google"),
     ("pichle page pe jao", "go back"), ("is page ko 3 points mein batao", "summarize this page in 3 points"), ("is article ka summary do", "summarize this article"), ("yeh kab publish hua", "when was this published"), ("google kholo naye tab mein", "open google in a new tab"),
     ("naya word document kholo", "open a new word document"), ("ek nayi excel sheet kholo", "open a new excel sheet"), ("naya word kholo", "open a new word document"), ("ise word mein paste karo", "paste it in word"), ("naye word document mein paste karo", "paste it in a new word document"),
     ("screenshot leke word mein paste karo", "take a screenshot and paste it in word"), ("is page mein jao", None), ("brave mein youtube kholo", "open youtube in brave"), ("youtube brave mein kholo", "open youtube in brave"), ("enter dabao", "press enter"), ("escape do baar dabao", "press escape 2 times"), ("teen baar tab dabao", "press tab 3 times"), ("sab select karo", "select everything"),
     ("sab select karke copy karo", "select everything and copy it"), ("sab copy karo", "copy everything"), ("do gaane aage badhao", "skip 2 songs"), ("chrome hang ho gaya hai", "chrome is stuck"), ("word atak gaya", "word is stuck"), ("chrome ko zabardasti band karo", "force close chrome"),
     ("chrome chhod ke sab band karo", "close all apps except chrome"), ("mujhe notepad chahiye", "open notepad"), ("youtube dikhao", "open youtube"), ("airport ka rasta dikhao", "directions to airport"), ("airport kaise jaun", "directions to airport"),
     ("chrome left mein aur notepad right mein karo", "put chrome on the left and notepad on the right"), ("yeh window chhupa do", "minimize this window"), ("sab kuch chhupa do", "minimize everything"), ("camera se photo lo", "take a picture with my camera"),
     ("aaj ke downloads dikhao", "show me today's downloads"), ("awaaz bilkul band kar do", "mute"), ("meri awaaz seekho", "learn my voice"), ("meri awaaz phir se yaad kar lo", "learn my voice"), ("mari awaaz olakho", "learn my voice"), ("meri awaaz bhool jao", "forget my voice"), ("meri awaaz kaisi hai", None), ("mujhe paani chahiye", None), ("main atak gaya", None), ("aage kaise jaun", None), ("folder mein kaise jaun", None),
     ("timer mein kitna time bacha hai", "how much time is left on the timer"), ("timer ma ketlo samay baki che", "how much time is left on the timer"), ("1 litre mein kitne ml hote hain", "how many ml in 1 litre"),
     ("right wale tabs band karo", "close the tabs on the right"), ("left side ke tabs band karo", "close the tabs on the left"), ("baaki tabs band karo", "close the other tabs"), ("baaki saare tabs band kar do", "close the other tabs"), ("is gaane ke lyrics dikhao", "lyrics of this song"),
     ("blue harbour ke lyrics dikhao", "lyrics of blue harbour"), ("battery saver chalu karo", "turn on battery saver"), ("battery saver band karo", "turn off battery saver"), ("wifi networks dikhao", "show me the wifi networks"), ("yeh page dobara kholo", "open this page again"),
     ("gaana 1.5 speed pe chalao", "play at 1.5x speed"), ("video 2x pe chalao", "play at 2x speed"), ("normal speed pe karo", "play at normal speed"), ("aur niche karo", "scroll down"), ("thoda aur upar", "scroll up"), ("page ke end mein jao", "scroll to the bottom"),
     ("sabse upar jao", "scroll to the top"), ("video full screen karo", "make the video full screen"), ("chrome full screen karo", "make chrome full screen"), ("wifi aur bluetooth band karo", "turn off wifi and bluetooth"), ("awaaz aur brightness kam karo", "turn down the volume and the brightness"),
     ("ek note likho doodh lana hai", "make a note that doodh lana hai"), ("github pe jao", "go to github"), ("chrome kholo aur github pe jao", "open chrome and go to github"), ("screen lock karo", "lock my PC"), ("gaana band karo aur screen lock karo", "pause the music and lock my PC"),
     ("goa pe jao", None), ("note likho", "write a note"), ("mera kaam full screen karo", None),
     ("screen band karo", "turn off the screen"), ("laptop ki screen off kar do", "turn off the screen"), ("screen pe kya hai", "what's on my screen"), ("meri screen par kya dikh raha hai", "what's on my screen"), ("ye kaunsi website hai", "what website am I on"),
     ("awaaz bahut zyada hai", "it's too loud"), ("awaaz bahut kam hai", "it's too quiet"), ("screen bahut bright hai", "my screen is too bright"), ("10 second aage karo", "skip ahead 10 seconds"), ("video ko das second peeche karo", "go back 10 seconds"),
     ("teen tab kholo", "open 3 tabs"), ("2 naye tab kholo", "open 2 tabs"), ("ek tab kholo", "open a new tab"), ("pehla video chalao", "play the first video"), ("teesra link kholo", "open the third link"), ("subtitles chalu karo", "turn on captions"), ("captions band karo", "turn off captions"),
     ("notepad pe jao", "go to notepad"), ("downloads mein jao", "go to downloads"), ("ghar pe jao", None), ("gym mein jao", None), ("gaana wapas chalao", "resume the music"), ("agla gaana", "next song"), ("agla gaana lagao", "next song"), ("pichla gaana lagao", "previous song"),
     ("10 minute baad chrome band karo", "close chrome in 10 minutes"), ("10 minute baad pc shutdown karo", "shut down my computer in 10 minutes"), ("raat ko 11 baje laptop band karo", "shut down my computer at 11 pm"), ("good night, pc band karo", "shut down my computer"), ("aaj raat laptop band karna", None), ("my laptop band karo", "shut down my computer"), ("thanks ravi likho", "type thanks ravi"), ("10 se 15 minute mein pc band karo", None), ("shaam 6 baje lofi bajao", "play lofi at 6 pm"), ("chrome 10 minute baad band karo", "close chrome in 10 minutes"),
     ("9 baje ki news chalao", "play 9 baje ki news"), ("Das baje lofi bajao", "play lofi at 10"), ("Saadhe 5 baje lofi bajao", "play lofi at 5:30"),
     ("volume kam karo", "volume down"), ("brightness kam karo", "brightness down"), ("screen dim karo", "brightness down"), ("screen thodi dim kar do", "brightness down"), ("screen bright karo", "brightness up"),
     ("screen full bright karo", "full brightness"), ("screen ki light kam karo", "brightness down"), ("screen no prakash ochho karo", "brightness down"), ("gaane ki aawaz kam karo", "volume down"), ("light kam karo", None), ("room ki light kam karo", None), ("screen dim mat karo", None),
     ("chrome kholo aur screen dim karo", "open chrome and brightness down"), ("screen ki brightness badhao", "brightness up"), ("brightness 40 karo", "set brightness to 40"), ("awaaz badhao", "volume up"), ("awaaz thodi kam karo", "volume down"), ("volume thoda kam karo", "volume down"), ("thoda volume badhao", "volume up"), ("awaj thodo ochho karo", "volume down"), ("brightness thodi si kam karo", "brightness down"),
     ("phir se bolo", "say that again"), ("ek baar phir bolo", "say that again"), ("fari thi bolo", "say that again"), ("tumne kya kaha", "say that again"), ("tum kya kya kar sakte ho", "what can you do"), ("tame shu kari shako cho", "what can you do"), ("tum kya kar rahe ho", None), ("2 acre mein kitne square feet hote hain", "how many square feet in 2 acre"), ("ek acre ma ketla guntha thay", "how many guntha in one acre"), ("drawer mein kitne chamche hai", None), ("hum kya kar sakte hai", None), ("tum kya kya kar sakte ho?", "what can you do"), ("mera laptop slow kyun hai?", "why is my laptop so slow"),
     ("lease.pdf maine last time kab kholi thi", "when did I last open lease.pdf"), ("lease.pdf kisne banaya", "who made lease.pdf"), ("rent bill.pdf kahan se aayi", "where did rent bill.pdf come from"), ("lease.pdf kyare kholyu hatu", "when did I last open lease.pdf"),
     ("lease.pdf kab download kiya tha", "when did I download lease.pdf"), ("maine rent bill.pdf kab download ki thi", "when did I download rent bill.pdf"), ("maine rent bill.pdf kab download kiya", "when did I download rent bill.pdf"),
     ("battery batao", "how much battery is left"), ("बैटरी बताओ", "how much battery is left"), ("બેટરી કેટલી છે", "how much battery is left"), ("डॉलर का रेट बताओ", "what's the dollar rate today"), ("कितनी बैटरी बची है", "how much battery is left"),
     ("हर रोज सुबह 8 बजे मुझे बैटरी बताओ", "every day at 8 am tell me how much battery is left"), ("દરરોજ સવારે 8 વાગે મને બેટરી કહો", "every day at 8 am tell me how much battery is left"), ("मम्मी को 8 बजे बैटरी बताओ", None),
     ("maine aaj kya download kiya", "what did I download today"), ("मैंने आज क्या डाउनलोड किया", "what did I download today"), ("brave mein naya tab kholo", "open a new tab in brave"), ("ब्रेव में नया टैब खोलो", "open a new tab in brave"), ("naya tab chrome mein kholo", "open a new tab in chrome"),
     ("sab tab band karo", None), ("baaki sab window band karo", "close all the other windows"), ("बाकी सब विंडो बंद करो", "close all the other windows"), ("desktop dikhao", "show the desktop"), ("sab kuch band karo", "close sab kuch"), ("mari battery ketli chhe e kaho", "how much battery is left"), ("dollar ka rate batao", "what's the dollar rate today"), ("kal ka mausam batao", "what's the weather tomorrow"),
     ("roz subah 8 baje mujhe battery batao", "every day at 8 am tell me how much battery is left"), ("har ghante time batao", "every hour tell me the time"), ("roz subah 9 baje dollar ka rate batao", "every day at 9 am tell me the dollar rate"),
     ("roj savare 8 vage mane battery ketli chhe e kaho", "every day at 8 am tell me how much battery is left"), ("subah 8 baje mausam batao", "at 8 am tell me the weather"), ("kal subah 8 baje mausam kaisa rahega", None),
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
     ("mera pc kal kitni der chala", "how long was my pc on yesterday"), ("aaj mera laptop kitne ghante on tha", "how long was my pc on today"), ("maru pc aaje ketla kalak chalyu", "how long was my pc on today"),
     ("mera pc kab soya tha", "when did my pc last sleep"), ("laptop kitni der soya", "how long did my pc sleep"), ("maru laptop kyare sleep thayu", "when did my pc last sleep"),
     ("vlc kahan install hai", "where is vlc installed"), ("vlc app kidhar installed hai", "where is vlc installed"),
     ("meri saari lists dikhao", "show my lists"), ("meri kitni lists hai", "show my lists"), ("mari badhi lists batavo", "show my lists"), ("meri shopping list phone par bhej do", "send my shopping list to my phone"),
     ("mari shopping list mara phone par moklo", "send my shopping list to my phone"), ("shopping list delete karo", "clear my shopping list"), ("shopping list khali kar do", "clear my shopping list"),
     ("shopping list se doodh to-do list mein daalo", "move doodh from my shopping list to my to-do list"), ("doodh aur bread shopping list se packing list me move karo", "move doodh, bread from my shopping list to my packing list"),
     ("shopping list se doodh hatao", "remove doodh from my shopping list"), ("to-do list mein bank ka kaam likho", "add bank ka kaam to my to-do list"),
     ("शॉपिंग लिस्ट में दूध डालो", "add दूध to my shopping list"), ("મારી શોપિંગ લિસ્ટ બતાવો", "what's on my shopping list"), ("શોપિંગ લિસ્ટમાં દૂધ ઉમેરો", "add દૂધ to my shopping list"),
     ("5 baje wala reminder 6 baje kar do", "move my 5 reminder to 6"), ("dawai wala reminder subah 10 baje kar do", "move my dawai reminder to 10 am"), ("mera alarm 7 baje kar do", "move my alarm to 7"),
     ("alarm 10 minute aage badha do", "move my alarm by 10 minutes"), ("reminder ko kal shaam 6 baje shift karo", "move my reminder to tomorrow at 6 pm"), ("5 વાગ્યાનું રિમાઇન્ડર 6 વાગ્યે કરી દો", "move my 5 reminder to 6"), ("5 बजे वाला रिमाइंडर 6 बजे कर दो", "move my 5 reminder to 6"), ("timer band karo", "stop the timer"), ("alarm band karo", "stop the alarm"), ("sab alarm band karo", "cancel all alarms"), ("alarm cancel karo", "cancel the alarm"), ("mere reminders dikhao", "show my reminders"),
     ("Google pe weather search karo", "search Google for weather"), ("mausam search karo", "search for mausam"), ("youtube pe python tutorial dhoondo", "search youtube for python tutorial"),
     ("Notepad mein hello likho", "type hello in Notepad"), ("hello type karo", "type hello"), ("neeche scroll karo", "scroll down"), ("upar jao", "scroll up"), ("wapas jao", "go back"),
     ("Chrome dobara kholo", "open Chrome"), ("Notepad phir se kholo", "open Notepad"), ("ક્રોમ ફરીથી ખોલો", "open Chrome"),
     ("computer lock karo", "lock my PC"), ("PC band karo", "shut down my computer"), ("computer restart karo", "restart my computer"), ("laptop hibernate karo", "hibernate the computer"), ("pc ko hibernate kar do", "hibernate the computer"),
     ("PC dobara chalu karo", "restart my computer"), ("पीसी दोबारा चालू करो", "restart my computer"), ("લેપટોપ બંધ કરો", "shut down my computer"),  # ("close laptop", 12-24)
     ("મારું લેપટોપ બંધ કરો", "shut down my computer"), ("લેપટોપ લોક કરો", "lock my PC"), ("લેપટોપ રીસ્ટાર્ટ કરો", "restart my computer"),
     ("london mein kitne baje hain", "what time is it in london"), ("abhi new york mein kya time hai", "what time is it in new york"), ("maine aaj kya kiya", "what did I do today"), ("maine is hafte kya kiya", "what did I do this week"), ("is saal maine kya kiya", "what did I do this year"), ("pichhle mahine maine kya kiya", "what did I do last month"), ("aa varshe me shu karyu", "what did I do this year"),
     ("battery 20 percent ho jaye to batana", "tell me when my battery is at 20 percent"), ("jab battery full ho jaye to mujhe batana", "tell me when my battery is full"), ("download ho jaye to bata dena", "tell me when the download is done"),
     ("purane screenshots delete karo", "delete my old screenshots"), ("ye page mere phone par bhejo", "send this page to my phone"), ("isko translate karo", "translate this"), ("isse hindi me translate karo", "translate this to Hindi"),
     ("isko hindi me translate karo", "translate this to Hindi"), ("ye text english mein translate karo", "translate this text to English"), ("ise chhota karo", "make this shorter"), ("spelling theek karo", "fix the spelling"),
     ("aaj maine kya download kiya", "what did I download today"), ("is hafte maine kya download kiya", "what did I download this week"), ("mera antivirus on hai kya", "is my antivirus on"), ("firewall chalu hai", "is my firewall on"),
     ("ek ghante ke liye notifications band karo", "stop notifications for 1 hour"), ("notifications 6 baje tak band karo", "stop notifications until 6"), ("kitna battery bacha hai aur time kya hua hai", "how much battery is left and what time is it"),
     ("kitne alarm lage hain", "how many alarms do I have"), ("aaj kya fail hua", "what failed today"), ("kal maine tumse kya pucha tha", "what did I ask you yesterday"), ("maine aaj tumse kya kya poocha", "what did I ask you today"), ("mera last sawal kya tha", "what was my last question"),
     ("kya windows ka koi update hai", "is there a windows update"), ("sabse zyada memory kaun le raha hai", "which app is using the most memory"), ("kaunsi app sabse zyada battery kha rahi hai", "which app is using the most battery"), ("mera printer kaun sa hai", "which printer do I have"),
     ("keyboard kis language mein hai", "what's my keyboard language"), ("night light on hai kya", "is night light on"), ("tumhe mere baare mein kya pata hai", "what do you know about me"), ("tane mara vishe shu khabar chhe", "what do you know about me"),
     ("kal maine kya kiya", "what did I do yesterday"), ("aaje me shu karyu", "what did I do today"), ("mic chal raha hai kya", "is my mic working"), ("mera mic kaam kar raha hai", "is my mic working"),
     ("mera aakhri note padho", "read my last note"), ("mera last download kahan hai", "where is my last download"), ("clipboard saaf karo", "clear my clipboard"), ("maine isse pehle kya copy kiya tha", "what did I copy before this"),
     ("wifi band karo", "turn off wifi"), ("bluetooth chalu karo", "turn on bluetooth"), ("mera wifi on karo", "turn on wifi"), ("night light chalu karo", "turn on night light"), ("hotspot on karo", "turn on hotspot"), ("airplane mode band karo", "turn off airplane mode"),
     ("meri last screenshot paint mein kholo", "open my last screenshot in paint"), ("mera last video vlc mein chalao", "open my last video in vlc"),
     ("is folder mein kya hai", "what's in this folder"), ("downloads folder mein kya hai", "what's in my downloads"), ("mere downloads mein kitni files hain", "how many files are in my downloads"), ("is file ko delete kar do", "delete this file"),
     ("is folder ko date se sort karo", "sort this folder by date"), ("downloads ko size ke hisab se sort karo", "sort my downloads by size"), ("mere downloads ko folders mein sort karo", "organize my downloads"), ("desktop saaf kar do", "organize my desktop"), ("naam se sort karo", "sort this folder by name"), ("bade icons dikhao", "show large icons"),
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
     ("ye file kitni badi hai", "how big is this file"), ("is video ka size kya hai", "how big is this video"), ("ye photo kab download ki thi", "when did i download this photo"), ("aa file kyare banavi", "when was this file made"), ("ye pdf kahan hai", "where is this pdf"),
     ("is file ko hindi mein batao", "translate this file to hindi"), ("ye file kab tak chahiye", None), ("ye photo kitni achhi hai", None), ("is video ka size kam karo", "make this video smaller"),
     ("ye file kisne banayi", "who made this file"), ("ye document kis app se bana hai", None), ("ye photo kis app se banayi hai", "which program made this photo"), ("ye file kahan se download ki thi", "where did this file come from"), ("kya ye file safe hai", "is this file safe"), ("is file mein virus hai kya", "is this file safe"),
     ("ye file maine last kab kholi thi", "when did i last open this file"), ("is file ka naam copy karo", "copy the name of this file"), ("in do files ko compare karo", "compare these two files"), ("kya ye dono files same hain", "compare these two files"), ("hidden files dikhao", "show hidden files"), ("hidden files chhupao", "hide hidden files"),
     ("file extension dikhao", "show file extensions"), ("yahan terminal kholo", "open terminal here"), ("downloads mein powershell kholo", "open powershell in my downloads"), ("terminal kholo", "open terminal"), ("is photo ko blur karo", "blur this photo"), ("is photo ko thoda blur kar do", "blur this photo a little"), ("is photo par happy birthday likho", "write happy birthday on this photo"),
     ("in photos ko side by side rakho", "put these photos side by side"), ("is pdf mein page number daalo", "add page numbers to this pdf"), ("ye file kisne dekhi", None), ("is photo ke baare mein likho", None),
     ("is file mein kya karna hai", None), ("is photo ko chhota karo", "make this photo smaller"), ("ye pdf compress kar do", "make this pdf smaller"), ("is video ko chhota karo", "make this video smaller"), ("is video se audio nikal do", "extract the audio from this video"), ("is video ki awaaz hata do", "remove the sound from this video"),
     ("is video ko mp3 bana do", "convert this video to mp3"), ("is video ko 0:10 se 0:40 tak kaat do", "trim this video from 0:10 to 0:40"), ("is photo ko delete karo", "delete this photo"), ("is photo ko square mein crop karo", "crop this photo to a square"), ("is photo ko crop karo", "crop this photo"), ("is photo ko thoda bright karo", "make this photo a little brighter"),
     ("is photo ko dark kar do", "make this photo darker"), ("in photos ko passport size bana do", "crop these photos to passport size"), ("in videos ko jod do", "merge these videos"), ("in photos ka collage bana do", "make a collage of these photos"), ("in photos ka video bana do", "make a slideshow from these photos"), ("is video ko flip karo", "flip this video"), ("screen ko bright karo", "brightness up"), ("is pdf ko documents mein daal do", "move this pdf to documents"),
     ("ye video desktop pe copy karo", "copy this video to desktop"), ("is photo ka naam beach rakh do", "rename this photo to beach"), ("is video ko music mein sunao", None), ("ye video kaisa hai", None), ("is video ko band karo", None), ("is image ka size kam karo", "make this image smaller"),
     ("is photo se text nikalo", "extract the text from this photo"), ("is photo ka text copy karo", "copy the text from this photo"), ("in photos mein se text nikal do", "extract the text from these photos"), ("is pdf ko word mein convert karo", "convert this pdf to word"),
     ("aa pdf mathi text kadho", "extract the text from this pdf"), ("is pdf ko split karo", "split this pdf"), ("is pdf ke pages alag alag karo", "split this pdf"), ("is photo ko text mein badal do", "convert this photo to text"),
     ("is photo ko jpg mein convert karo", "convert this photo to jpg"), ("is file ko pdf bana do", "convert this file to pdf"), ("in pdfs ko merge karo", "merge these pdfs"), ("in photos ko ek pdf mein jod do", "merge these photos"),
     ("in photos ka ek pdf banao", None), ("is photo ko ghuma do", "rotate this photo"), ("is photo ko left ghumao", "rotate this photo to the left"), ("is folder mein kitne photos hain", "how many photos are in this folder"),
     ("is photo ko wallpaper bana do", "set this photo as my wallpaper"), ("in photos ko naye folder trip mein daalo", "move these photos into a new folder called trip"), ("downloads ki saari pdf documents mein daal do", "move all the pdfs in my downloads to documents"),
     ("downloads se saari zip files delete karo", "delete all the zip files in my downloads"), ("saari photos delete karo", None),
     ("jo file tumne delete ki wo wapas lao", "bring back the files you deleted"), ("maine jo photo delete ki wo wapas lao", "restore the photo i deleted"),
     ("downloads mein kitni pdf hai", "how many pdfs are in my downloads"), ("photo chhota hai", None), ("ye photo kaisi hai", None),
     ("last document print karo", "print my last document"), ("last document mere phone pe bhejo", "send my last document to my phone"), ("last screenshot copy karo", "copy my last screenshot"), ("chhello document kholo", "open my last document"),
     ("jo file abhi download hui wo kholo", "open the file i just downloaded"), ("abhi jo pdf download ki wo print karo", "print the pdf i just downloaded"), ("abhi download ki hui file kahan hai", "where is the file i just downloaded"),
     ("jo file abhi save ki wo kholo", "open the file i just saved"), ("maine file kahan save ki", "where did i save that file"), ("jo link maine copy kiya wo kholo", "open the link i copied"), ("copy kiya hua link kholo", "open the link i copied"),
     ("notifications band karo", "turn off notifications"), ("do not disturb chalu karo", "turn on do not disturb"), ("vlc mein mera last video chalao", "open vlc and play my last video"), ("last gaana phir se bajao", "play the last song again"), ("pichla gana phir se chalao", "play the last song again"), ("abhi jo file download ki wo kholo", "open the file i just downloaded"),
     ("goa ki photos mere phone pe bhejo", "send my goa photos to my phone"), ("goa ki photos delete karo", "delete my goa photos"), ("goa ki photos kahan hain", "where are my goa photos"), ("lease wali pdf print karo", "print my lease pdf"),
     ("mujhe paani ka yaad dilana band karo", "stop reminding me about paani"), ("yaad dilana band karo", "stop reminding me"),
     ("mera last download delete karo", "delete my last download"), ("stopwatch shuru karo", "start a stopwatch"), ("stopwatch band karo", "stop the stopwatch"), ("sikka uchhalo", "flip a coin"), ("mujhe 5 baje tak disturb mat karo", "don't disturb me until 5"), ("ek ghante tak disturb mat karna", "don't disturb me for 1 hour"), ("mujhe disturb mat karo", "don't disturb me"), ("mera aakhri note delete karo", "delete my last note"), ("spotify ki awaaz 30 kar do", "set the volume of spotify to 30"), ("spotify ki awaaz kam karo", "turn spotify down"), ("chrome ki awaaz band karo", "mute chrome"), ("2340 ka 17 percent kitna hota hai", "what is 17% of 2340"), ("25 guna 4 kitna hota hai", "what is 25 times 4"),
     ("5 plus 7 kitna hota hai", "what is 5 plus 7"),
     ("is window ka screenshot lo", "take a screenshot of this window"), ("chrome ka screenshot lo", "take a screenshot of chrome"), ("whatsapp ka ss lo", "take a screenshot of whatsapp"), ("last screenshot mein kya likha hai", "what does my last screenshot say"),
     ("mere last 3 photos ka pdf banao", "make a pdf of my last 3 photos"), ("mara chhella tran photos nu collage banavo", "make a collage of my last 3 photos"), ("mera pc koi use kar raha hai kya", "is anyone using my pc"), ("mera pc koi le gaya", None), ("C drive kyun bhari hai", "why is my c drive full"), ("c drive mein kya bhara hai", "why is my c drive full"),
     ("disk kyun full hai", "why is my disk full"), ("laptop itna slow kyun chal raha hai", "why is my laptop so slow"), ("mera laptop slow kyun hai", "why is my laptop so slow"),
     ("maru laptop kem slow chale chhe", "why is my laptop so slow"), ("mera internet slow kyu hai", "why is my internet so slow"), ("wifi kyu nahi chal raha", "why is my internet so slow"), ("internet kem slow chhe", "why is my internet so slow"), ("net chaltu nathi", "why is my internet so slow"), ("ss kahan hai", "where is the screenshot"), ("screenshot kidhar save hua", "where is the screenshot"), ("mera screenshot kahan gaya", "where is the screenshot"), ("screenshot kyan chhe", "where is the screenshot"),
     ("screenshot kholo", "open my last screenshot"), ("ss dikhao", "open my last screenshot"), ("mic kaam nahi kar raha", "is my mic working"), ("mera bluetooth nahi chal raha hai", "is my bluetooth on"), ("laptop ki awaaz nahi aa rahi hai", "what's the volume"),
     ("speaker kaam kartu nathi", "what's the volume"), ("wifi band karo", "turn off wifi"),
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
     ("kaunsa app zyada battery kha raha hai", "which app is using the most battery"), ("copy karo", "copy this"), ("usko copy karo", "copy it"), ("tene copy karo", "copy it"), ("isko copy karo", "copy this"), ("paste kar do", "paste it"), ("chrome kholje", "open chrome"), ("mara laptop ne lock karo", "lock my PC"), ("copy karo ye file desktop par", None), ("aaj meeting kya hai", None),
    ]
    for said, want in (("aaj suraj kab dubega pune me", "what time is sunset today in pune"), ("kal suryoday kitne baje hai", "what time is sunrise tomorrow"), ("કાલે સૂર્યાસ્ત ક્યારે છે", "what time is sunset tomorrow"), ("kal chutti hai kya", "is tomorrow a holiday"), ("कल छुट्टी है क्या", "is tomorrow a holiday"),
                       ("mere downloads me sabse bada folder kaunsa hai", "what's the biggest folder in my downloads"), ("mera sabse bada video kaunsa hai", "what's my biggest video"), ("chrome kitni ram le raha hai", "how much ram is chrome using"), ("क्रोम कितनी रैम ले रहा है", "how much ram is chrome using"), ("मेरा सबसे बड़ा वीडियो कौन सा है", "what's my biggest video"), ("આવતીકાલે રજા છે", "is tomorrow a holiday"),
                       ("maine kal kya khola tha", "what did I open yesterday"), ("pc ke saath kaunse apps start hote hai", "which apps start with my pc"), ("meri battery kitni purani hai", "how old is my battery")):
        assert (english(said) or "").lower() == want.lower(), (said, english(said))
    for said, want in (("mere pc mein kitni jagah bachi hai", "how much space is left on my pc"), ("મારા પીસીમાં કેટલી જગ્યા બાકી છે", "how much space is left on my pc"), ("mere paas kitne photos hai", "how many photos do I have"), ("मेरे पास कितने वीडियो हैं", "how many videos do I have"),
                       ("mere kitne notes hai", "how many notes do I have"), ("sabse purani photo kaunsi hai", "what's my oldest photo"), ("meri sabse lambi video kaunsi hai", "what's my longest video"), ("mere pc ka naam kya hai", "what is my computer name"),
                       ("mera wifi kaunsa hai", "which wifi am I on"), ("aaj mausam kaisa hai Pune mein", "what's the weather in Pune today"), ("awaaz kitni hai", "what's the volume"), ("અવાજ કેટલો છે", "what's the volume"), ("આજે મેં શું ડાઉનલોડ કર્યું", "what did I download today")):
        assert (english(said) or "").lower() == want.lower(), (said, english(said))
    for said, want in (("mic band karo", "turn off my mic"), ("mic on karo", "turn on my mic"), ("माइक बंद करो", "turn off my mic"), ("માઈક બંધ કરો", "turn off my mic"), ("speaker band karo", "mute the sound"), ("speaker chalu karo", "unmute the sound"),
                       ("internet band karo", "turn off the internet"), ("net chalu karo", "turn on the internet"), ("mera pehla reminder kab hai", "which reminder is next"), ("agla reminder kab ka hai", "which reminder is next")):
        assert english(said) == want, (said, english(said))
    for said, want in (("folder banao aur kholo", "make a new folder and open it"), ("ek folder banao aur use kholo", "make a new folder and open it"), ("trips naam ka folder banao aur kholo", "make a folder named trips and open it"),
                       ("chrome kholo aur notepad kholo", "open chrome and open notepad"), ("notepad kholo aur use band karo", "open notepad and close it"), ("use band karo", "close it"), ("usko kholo", "open it"), ("naya saal kab hai", "when is new year"), ("naya saal mubarak", None), ("naya folder banao", "make a new folder"), ("desktop pe ek folder banao project naam ka", "make a folder named project on my desktop"), ("project naam ka folder banao", "make a folder named project"), ("एक नया फोल्डर बनाओ", "make a new folder"),
                       ("naya folder desktop pe banao", "make a new folder on my desktop"), ("downloads mein trips naam ka folder bana do", "make a folder named trips in my downloads"), ("maa ke naam ka folder banao", "make a folder named maa"), ("recording band karo", "stop the recording"), ("page refresh karo", "refresh the page"),
                       ("resume file kahan hai", "where is my resume file"), ("mujhe 10 minute baad yaad dilana", "remind me in 10 minutes"), ("मुझे दस मिनट बाद याद दिलाना", "remind me in 10 minutes"), ("વોલ્યુમ પચાસ કરો", "set volume to 50"), ("volume saath karo", "set volume to 60"), ("brightness assi percent karo", "set brightness to 80"), ("वॉल्यूम सौ करो", "set volume to 100")):
        assert english(said) == want, (said, english(said))
    for said, want in (("maine kya miss kiya", "what did I miss"), ("mere peeche kya hua", "what did I miss"), ("jab main nahi tha tab kya hua", "what did I miss"), ("kuch naya hai kya", "what did I miss"), ("koi update hai", "what did I miss"), ("मैंने क्या मिस किया", "what did I miss"),
                       ("sabse bhari app band karo", "close the heaviest app"), ("sabse zyada ram khane wali app band karo", "close the heaviest app")):
        assert english(said) == want, (said, english(said))
    for said, want in (("aaj mera kya plan hai", "what do I have to do today"), ("aaj ka plan batao", "what do I have to do today"), ("mera aaj ka plan kya hai", "what do I have to do today"), ("aaj mujhe kya kya karna hai", "what do I have to do today"),
                       ("kal mera kya plan hai", "what do I have to do tomorrow"), ("mujhe kal kya karna hai", "what do I have to do tomorrow"), ("aaje mare shu karvanu che", "what do I have to do today"), ("आज मुझे क्या करना है", "what do I have to do today"), ("आज मेरा क्या प्लान है", "what do I have to do today"), ("आज का प्लान बताओ", "what do I have to do today"),
                       ("આજે મારે શું કરવાનું છે", "what do I have to do today"), ("કાલે મારે શું કરવાનું છે", "what do I have to do tomorrow"), ("આજનો પ્લાન શું છે", "what do I have to do today"),
                       ("aaj mera plan hai", None), ("aaj kya karna hai is file ka", None), ("aaj ka plan cancel", None),
                       ("meri to do list kya hai", "what's on my to-do list"), ("mari list ma shu che", "what's on my list"), ("maine last note me kya likha tha", "read my last note"), ("is hafte maine kitne notes banaye", "how many notes did I make this week"),
                       ("kal ke notes dikhao", "show my notes from yesterday"), ("mera alarm baja kya", "did my alarm ring"), ("subah alarm baja tha kya", "did my alarm ring"), ("maru alarm vagyu", "did my alarm ring"), ("research ho gaya kya", "is my research ready"),
                       ("kya tum sun rahe ho", "are you listening"), ("tum mujhe sun sakte ho", "are you listening"), ("tame sambhlo cho", "are you listening"), ("meri awaaz aa rahi hai", "can you hear me"),
                       ("maro avaj aave che", "can you hear me"), ("tum kab se chal rahe ho", "how long have you been running"), ("क्या तुम सुन रहे हो", "are you listening"), ("मेरी आवाज़ आ रही है क्या", "can you hear me"), ("तुम कब से चल रहे हो", "how long have you been running"),
                       ("તમે સાંભળો છો", "are you listening"), ("મારો અવાજ આવે છે", "can you hear me"),
                       ("मेरी रिसर्च हो गई क्या", "is my research ready"), ("મારું રિસર્ચ થઈ ગયું", "is my research ready"), ("મારું એલાર્મ વાગ્યું", "did my alarm ring"), ("पिछले नोट में क्या लिखा था", "read my last note"), ("tum abhi kya kar rahe ho", "what are you working on"), ("maine tumse last kab baat ki thi", "when did we last speak"), ("aaj laptop kab chalu kiya tha", "when did I turn on my laptop today")):
        assert english(said) == want, (said, english(said))
    assert english("mera alarm baja kya?") == "did my alarm ring" and english("kal ke notes dikhao?") and english("gaana band karu?") is None
    assert english("kal main kya kar raha tha") == english("kal maine kahan chhoda tha") == "what was I doing yesterday" and english("main kahan tak pahuncha tha") == "where did I leave off" == english("me shu karto hato")
    for said, want in (("meri behen ka birthday 4 march ko hai", "my sister's birthday is on 4 March"), ("meri behen ka janamdin kab hai", "when is my sister's birthday"), ("mera birthday 9 may ko aata hai", "my birthday is on 9 May"),
                       ("mera wifi password kya hai", "what is my wifi password"), ("maro locker code shu che", "what is my locker code"), ("mera locker code 4821 hai", "my locker code is 4821"), ("mera wifi password Kite7-Lamp3 yaad rakhna", "remember my wifi password is Kite7-Lamp3"),
                       ("mera password galat hai", None), ("mera pin 4821 hai", None), ("mera code chal nahi raha hai", None),
                       ("mera naam Kiran hai", "my name is Kiran"), ("mera naam hai Kiran", "my name is Kiran"), ("mera naam kya hai", "what is my name"), ("meri biwi ka naam Ana hai", "my wife's name is Ana"), ("mere plumber ka naam kya hai", "what is my plumber's name"),
                       ("mere plumber ka naam bhool jao", "forget my plumber's name"), ("mujhe peanuts se allergy hai", "I am allergic to peanuts"), ("mujhe kis cheez se allergy hai", "what am I allergic to"), ("mera naam kahan hai", None), ("mera naam aata hai", None), ("mere bhai ka naam aa raha hai", None), ("mera favourite gaana chal raha hai", None),
                       ("mera favourite rang konsa hai", "what's my favourite colour"), ("mujhe bahut allergy hai", None), ("mujhe bachpan se allergy hai", None), ("mujhe usse allergy hai", None), ("mera naam Ankita hai", "my name is Ankita"),
                       ("raat 11 baje internet band karo", "turn off the internet at 11 pm"), ("10 minute baad mic band karo", "turn off my mic in 10 minutes"), ("kal suryast kab tha", None), ("kal chutti thi kya", None), ("kal chutti hai kya", "is tomorrow a holiday"),
                       ("aaj ka mausam batao hindi mein", None), ("aaj ka mausam batao Surat mein", "what's the weather in Surat today"), ("teri file kahan hai", None), ("kal wali file kahan hai", None), ("mera favourite rang green hai", "my favourite colour is green"),
                       ("mera favourite colour kya hai", "what's my favourite colour"), ("hamari anniversary kab hai", "when is our anniversary"), ("mari ben no birthday 4 march e che", "my sister's birthday is on 4 March"), ("maru naam Kiran che", "my name is Kiran"),
                       ("mari patni nu naam shu che", "what is my wife's name"), ("mane peanuts ni allergy che", "I am allergic to peanuts"), ("मेरी बहन का जन्मदिन 4 मार्च को है", "my sister's birthday is on 4 March"), ("मेरा नाम किरण है", "my name is किरण"),
                       ("મારી બહેનનો જન્મદિવસ 4 માર્ચે છે", "my sister's birthday is on 4 March"), ("મારું નામ કિરણ છે", "my name is કિરણ")):
        assert english(said) == want, (said, english(said))
    for said in ("mera naam galat hai", "mera naam list mein hai", "mera naam pata hai", "mera naam mat bhoolna", "tumhara naam kya hai", "mere phone ka naam Nova hai", "meri behen ka birthday kal hai", "meri behen ka birthday hai", "mera favourite gaana kaisa hai", "mujhe bhi allergy hai", "mera naam bhi Kiran hai", "usko peanuts se allergy hai", "peanuts se allergy hai"):
        assert english(said) is None, (said, english(said))
    NEG = ["main kahan tak pahuncha tha is film me", "tum kya kar rahe ho kal", "maine usse last kab baat ki thi", "chai ki research kahan hoti hai", "kal alarm lagana hai kya", "kya hua bhai", "usne mujhe miss kiya", "kuch naya khana banao", "mere peeche kaun hai", "meri file kahan hai", "wo file kahan hai", "is folder mein kya banao", "folder banana seekhna hai", "file kaise banate hai", "mic achha hai kya", "mere bhai ke paas kitne photos hai", "awaaz kitni achhi hai", "sabse purani gaadi kaunsi hai", "mere paas kitne paise hai", "kal chutti chahiye", "kal chutti le raha hu", "usne kal kya khola", "meri gaadi kitni purani hai", "suraj kab aayega", "usne kal tumse kya pucha", "alarm lagao mat", "printer kharab hai", "windows saaf karo mat", "aaj exam mein kaun fail hua", "aaj kya hai", "kal kya karna hai", "usne aaj kya kiya", "mic kahan hai",
     "goa ki yaadein kahan", "usne kya download kiya", "antivirus kya hai",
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
    assert [re.compile.__globals__[x] for x in ("_MAXCACHE", "_MAXCACHE2")] == [4096, 2048], "what re itself reads"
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
