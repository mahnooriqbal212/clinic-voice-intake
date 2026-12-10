"""Fixed messages and fallback questions in every intake language.

Fixed texts cost no model call and always say exactly what was reviewed. The check-failed message keeps its
exact English sentence in every language, with a translation after it.
Urdu and Roman Urdu wording should be reviewed by a native speaker before real use.
"""

from datetime import datetime
from enum import StrEnum

from app.agent.schemas import Speaker, TranscriptTurn, new_turn
from app.db.models import IntakeLanguage

EN, UR, ROMAN = IntakeLanguage.ENGLISH, IntakeLanguage.URDU, IntakeLanguage.ROMAN_URDU

CHECK_FAILED_MESSAGE = "We could not check your answer. If this feels urgent, call emergency services now."


class FixedText(StrEnum):
    GREETING = "greeting"
    EMERGENCY = "emergency"
    CHECK_FAILED = "check_failed"
    ADVICE_REFUSAL = "advice_refusal"
    CLOSING = "closing"


FIXED_TEXTS: dict[FixedText, dict[IntakeLanguage, str]] = {
    FixedText.GREETING: {
        EN: (
            "Hello, I am the clinic's intake assistant. I will ask a few questions so your doctor is ready for "
            "your visit. I cannot give medical advice. What is the main problem that brings you to the clinic today?"
        ),
        UR: (
            "السلام علیکم، میں کلینک کا معلوماتی معاون ہوں۔ میں آپ سے چند سوال پوچھوں گا تاکہ آپ کے ڈاکٹر آپ کی "
            "ملاقات کے لیے تیار ہوں۔ میں طبی مشورہ نہیں دے سکتا۔ آج آپ کس بنیادی مسئلے کی وجہ سے کلینک آئے ہیں؟"
        ),
        ROMAN: (
            "Assalam o Alaikum, main clinic ka maloomati muawin hoon. Main aap se chand sawal poochunga taake aap "
            "ke doctor aap ki mulaqat ke liye tayyar hon. Main tibbi mashwara nahi de sakta. Aaj aap kis bunyadi "
            "masle ki wajah se clinic aaye hain?"
        ),
    },
    FixedText.EMERGENCY: {
        EN: (
            "Your answer may describe an emergency. Please call emergency services (1122) now or go to the nearest "
            "emergency department. Do not wait for your appointment."
        ),
        UR: (
            "آپ کا جواب کسی ہنگامی صورتحال کی نشاندہی کر سکتا ہے۔ براہ کرم ابھی ایمرجنسی سروس (1122) کو کال کریں یا "
            "قریبی ایمرجنسی میں جائیں۔ اپنی اپائنٹمنٹ کا انتظار نہ کریں۔"
        ),
        ROMAN: (
            "Aap ka jawab kisi emergency ki taraf ishara kar sakta hai. Barah-e-karam abhi emergency service (1122) "
            "ko call karein ya qareebi emergency mein jayein. Apni appointment ka intezar na karein."
        ),
    },
    FixedText.CHECK_FAILED: {
        EN: CHECK_FAILED_MESSAGE,
        UR: f"{CHECK_FAILED_MESSAGE}\nہم آپ کا جواب جانچ نہیں سکے۔ اگر یہ فوری لگے تو ابھی ایمرجنسی سروس کو کال کریں۔",
        ROMAN: (
            f"{CHECK_FAILED_MESSAGE}\nHum aap ka jawab check nahi kar sake. Agar yeh foran zaroori lage to abhi "
            "emergency service ko call karein."
        ),
    },
    FixedText.ADVICE_REFUSAL: {
        EN: "I cannot give medical advice, but I will pass your question to your doctor.",
        UR: "میں طبی مشورہ نہیں دے سکتا، لیکن آپ کا سوال آپ کے ڈاکٹر تک پہنچا دوں گا۔",
        ROMAN: "Main tibbi mashwara nahi de sakta, lekin aap ka sawal aap ke doctor tak pohncha doon ga.",
    },
    FixedText.CLOSING: {
        EN: (
            "Thank you. Your answers have been saved for your doctor. There is nothing more to do here. "
            "See you at your appointment."
        ),
        UR: (
            "شکریہ۔ آپ کے جوابات آپ کے ڈاکٹر کے لیے محفوظ کر لیے گئے ہیں۔ یہاں مزید کچھ کرنے کی ضرورت نہیں۔ "
            "ملاقات پر ملتے ہیں۔"
        ),
        ROMAN: (
            "Shukriya. Aap ke jawabat aap ke doctor ke liye mehfooz kar liye gaye hain. Yahan mazeed kuch karne "
            "ki zaroorat nahi. Mulaqat par milte hain."
        ),
    },
}

# A safe question for every field of the question plan, used when the question model fails or is blocked
TEMPLATE_QUESTIONS: dict[str, dict[IntakeLanguage, str]] = {
    "chief_complaint": {
        EN: "What is the main problem that brings you in today?",
        UR: "آج آپ کس بنیادی مسئلے کی وجہ سے آئے ہیں؟",
        ROMAN: "Aaj aap kis bunyadi masle ki wajah se aaye hain?",
    },
    "onset": {
        EN: "When did this problem start?",
        UR: "یہ مسئلہ کب شروع ہوا؟",
        ROMAN: "Yeh masla kab shuru hua?",
    },
    "location": {
        EN: "Where exactly do you feel it?",
        UR: "آپ کو یہ بالکل کہاں محسوس ہوتا ہے؟",
        ROMAN: "Aap ko yeh bilkul kahan mehsoos hota hai?",
    },
    "character": {
        EN: "How would you describe the feeling, for example sharp, dull or burning?",
        UR: "آپ اس احساس کو کیسے بیان کریں گے، مثلاً تیز، ہلکا یا جلن والا؟",
        ROMAN: "Aap is ehsaas ko kaise bayan karenge, maslan tez, halka ya jalan wala?",
    },
    "severity": {
        EN: "On a scale of 0 to 10, how bad is it?",
        UR: "0 سے 10 کے پیمانے پر یہ کتنا شدید ہے؟",
        ROMAN: "0 se 10 ke paimane par yeh kitna shadeed hai?",
    },
    "aggravating_relieving": {
        EN: "Does anything make it better or worse?",
        UR: "کیا کوئی چیز اسے بہتر یا بدتر کرتی ہے؟",
        ROMAN: "Kya koi cheez ise behtar ya badtar karti hai?",
    },
    "associated_symptoms": {
        EN: "Have you noticed any other symptoms along with it?",
        UR: "کیا آپ نے اس کے ساتھ کوئی اور علامات محسوس کی ہیں؟",
        ROMAN: "Kya aap ne is ke sath koi aur alamaat mehsoos ki hain?",
    },
    "medicines": {
        EN: "Are you taking any medicines at the moment, including ones bought without a prescription?",
        UR: "کیا آپ آج کل کوئی دوا لے رہے ہیں، بغیر نسخے کے خریدی گئی دوائیں بھی؟",
        ROMAN: "Kya aap aaj kal koi dawa le rahe hain, baghair nuskhe ke khareedi gayi dawaiyan bhi?",
    },
    "allergies": {
        EN: "Do you have any allergies to medicines, foods or anything else?",
        UR: "کیا آپ کو کسی دوا، کھانے یا کسی اور چیز سے الرجی ہے؟",
        ROMAN: "Kya aap ko kisi dawa, khane ya kisi aur cheez se allergy hai?",
    },
    "past_history": {
        EN: "Have you had any illnesses, operations or long-term conditions in the past?",
        UR: "کیا ماضی میں آپ کو کوئی بیماری، آپریشن یا دیرینہ مسئلہ رہا ہے؟",
        ROMAN: "Kya maazi mein aap ko koi bimari, operation ya purana masla raha hai?",
    },
    "patient_concerns": {
        EN: "Is there anything else you would like your doctor to know?",
        UR: "کیا کوئی اور بات ہے جو آپ اپنے ڈاکٹر کو بتانا چاہیں گے؟",
        ROMAN: "Kya koi aur baat hai jo aap apne doctor ko batana chahenge?",
    },
}


def fixed_text(kind: FixedText, language: IntakeLanguage) -> str:
    return FIXED_TEXTS[kind][language]


def template_question(field: str, language: IntakeLanguage) -> str:
    return TEMPLATE_QUESTIONS[field][language]


def greeting_turn(language: IntakeLanguage, at: datetime) -> TranscriptTurn:
    """The conversation's first message, written when the patient accepts the consent (no model call)."""
    return new_turn(Speaker.ASSISTANT, fixed_text(FixedText.GREETING, language), at)
