"""The consent a patient reads and accepts before the intake starts.

The wording lives here, with a version label, so the text a patient was shown and the version saved with their
consent can never disagree. Any change to the wording needs a new CONSENT_VERSION.
"""

from app.db.models import IntakeLanguage

CONSENT_VERSION = "v1"

CONSENT_TEXTS: dict[IntakeLanguage, str] = {
    IntakeLanguage.ENGLISH: (
        "Before your visit, this assistant will ask you some questions about how you feel and your health "
        "history. It writes a short summary for your doctor. The assistant does not diagnose, prescribe or give "
        "medical advice. Your doctor reads and checks everything. Your answers are stored securely and are shown "
        "only to your doctor. You can stop at any time and withdraw your consent; your answers will then be "
        "removed. If this feels like an emergency, do not use this assistant: call emergency services now."
    ),
    IntakeLanguage.URDU: (
        "آپ کی ملاقات سے پہلے یہ اسسٹنٹ آپ سے آپ کی طبیعت اور صحت کی پچھلی تفصیل کے بارے میں کچھ سوال پوچھے گا "
        "اور آپ کے ڈاکٹر کے لیے ایک مختصر خلاصہ لکھے گا۔ یہ اسسٹنٹ نہ بیماری کی تشخیص کرتا ہے، نہ دوا تجویز کرتا "
        "ہے اور نہ ہی طبی مشورہ دیتا ہے۔ آپ کا ڈاکٹر سب کچھ پڑھ کر خود جانچتا ہے۔ آپ کے جوابات محفوظ طریقے سے رکھے "
        "جاتے ہیں اور صرف آپ کے ڈاکٹر کو دکھائے جاتے ہیں۔ آپ کسی بھی وقت رک سکتے ہیں اور اپنی رضامندی واپس لے سکتے "
        "ہیں؛ اس صورت میں آپ کے جوابات مٹا دیے جائیں گے۔ اگر یہ ایمرجنسی لگے تو یہ اسسٹنٹ استعمال نہ کریں: ابھی "
        "ایمرجنسی سروس کو کال کریں۔"
    ),
    IntakeLanguage.ROMAN_URDU: (
        "Aap ki mulaqat se pehle yeh assistant aap se aap ki tabiyat aur sehat ki pichli tafseel ke baare mein "
        "kuch sawal poochay ga aur aap ke doctor ke liye ek mukhtasar khulasa likhay ga. Yeh assistant na bimari "
        "ki tashkhees karta hai, na dawa tajveez karta hai aur na hi tibbi mashwara deta hai. Aap ka doctor sab "
        "kuch parh kar khud jaanchta hai. Aap ke jawabat mehfooz tareeqe se rakhay jaate hain aur sirf aap ke "
        "doctor ko dikhaye jaate hain. Aap kisi bhi waqt ruk sakte hain aur apni razamandi wapas le sakte hain; "
        "us soorat mein aap ke jawabat mita diye jayenge. Agar yeh emergency lagay to yeh assistant istemal na "
        "karein: abhi emergency service ko call karein."
    ),
}
