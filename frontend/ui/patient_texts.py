"""Every word the patient page shows, in English, Urdu and Roman Urdu.

The assistant's own messages and the consent text come from the backend; these are the page's buttons, help and
error sentences. Placeholders such as {doctor} are filled in by the page.
"""

from enum import StrEnum

from ui.api import CONNECTION_FAILED, TIMED_OUT, ApiError
from ui.labels import Language


class Text(StrEnum):
    TITLE = "title"
    VISIT = "visit"
    CHOOSE_LANGUAGE = "choose_language"
    CONSENT_HEADING = "consent_heading"
    AGREE = "agree"
    STARTING = "starting"
    CHAT_PLACEHOLDER = "chat_placeholder"
    THINKING = "thinking"
    FINISH = "finish"
    FINISH_TITLE = "finish_title"
    FINISH_BODY = "finish_body"
    YES_FINISH = "yes_finish"
    NOT_YET = "not_yet"
    FINISHING = "finishing"
    MORE_OPTIONS = "more_options"
    WITHDRAW = "withdraw"
    WITHDRAW_TITLE = "withdraw_title"
    WITHDRAW_BODY = "withdraw_body"
    YES_WITHDRAW = "yes_withdraw"
    WITHDRAWN = "withdrawn"
    EMERGENCY_TITLE = "emergency_title"
    EMERGENCY_BODY = "emergency_body"
    CALL = "call"
    VOICE_HEADING = "voice_heading"
    RECORD = "record"
    LISTENING = "listening"
    CHECK_WORDS = "check_words"
    SEND_VOICE = "send_voice"
    THANK_YOU_TITLE = "thank_you_title"
    THANK_YOU_BODY = "thank_you_body"
    REFRESH_NOTE = "refresh_note"
    NO_LINK = "no_link"
    LINK_ENDED = "link_ended"
    BUSY = "busy"
    TOO_MANY = "too_many"
    VOICE_FAILED = "voice_failed"
    VOICE_TOO_LONG = "voice_too_long"
    OFFLINE = "offline"
    SLOW = "slow"
    CHECK_AGAIN = "check_again"
    TRY_AGAIN = "try_again"
    GENERIC = "generic"


LANGUAGE_NAMES: dict[Language, str] = {
    Language.ENGLISH: "English",
    Language.URDU: "اردو",
    Language.ROMAN_URDU: "Roman Urdu",
}

RIGHT_TO_LEFT = frozenset({Language.URDU})

TEXTS: dict[Language, dict[Text, str]] = {
    Language.ENGLISH: {
        Text.TITLE: "Before your visit",
        Text.VISIT: "Your visit with {doctor}: {when}",
        Text.CHOOSE_LANGUAGE: "Choose your language",
        Text.CONSENT_HEADING: "Please read this first",
        Text.AGREE: "I agree, let's start",
        Text.STARTING: "Starting…",
        Text.CHAT_PLACEHOLDER: "Type your answer here",
        Text.THINKING: "The assistant is reading your answer…",
        Text.FINISH: "I have finished",
        Text.FINISH_TITLE: "Finish now?",
        Text.FINISH_BODY: "Your answers so far will go to your doctor. This link will then stop working.",
        Text.YES_FINISH: "Yes, finish",
        Text.NOT_YET: "Not yet",
        Text.FINISHING: "Sending your answers to your doctor…",
        Text.MORE_OPTIONS: "More options",
        Text.WITHDRAW: "Stop and delete my answers",
        Text.WITHDRAW_TITLE: "Delete your answers?",
        Text.WITHDRAW_BODY: (
            "Your consent will be withdrawn and all your answers deleted. "
            "You can still talk to your doctor at your visit."
        ),
        Text.YES_WITHDRAW: "Yes, delete my answers",
        Text.WITHDRAWN: "Your answers have been deleted. Thank you. You can close this page.",
        Text.EMERGENCY_TITLE: "Need help now?",
        Text.EMERGENCY_BODY: "If this feels urgent, call emergency services now.",
        Text.CALL: "Call {number}",
        Text.VOICE_HEADING: "Answer by speaking",
        Text.RECORD: "Press the microphone, speak, then press stop",
        Text.LISTENING: "Listening to your recording…",
        Text.CHECK_WORDS: "Check the words. You can correct them before sending.",
        Text.SEND_VOICE: "Send this answer",
        Text.THANK_YOU_TITLE: "Thank you",
        Text.THANK_YOU_BODY: "Your answers have been sent to your doctor. You can close this page.",
        Text.REFRESH_NOTE: "If you close or refresh this page, just open your link again.",
        Text.NO_LINK: "Please open the link the clinic sent you.",
        Text.LINK_ENDED: (
            "This link is no longer active. If you have already answered, there is nothing more to do. "
            "Otherwise, please ask the clinic for a new link."
        ),
        Text.BUSY: "Your last message is still being answered. Please wait a moment.",
        Text.TOO_MANY: "Please wait about {seconds} seconds and try again.",
        Text.VOICE_FAILED: "We could not hear that clearly. Please try again or type your answer.",
        Text.VOICE_TOO_LONG: "This recording is too long. Please give a shorter answer or type it.",
        Text.OFFLINE: "We cannot reach the clinic right now. Please try again in a moment.",
        Text.SLOW: "This is taking longer than usual. Please wait a moment, then check for a reply.",
        Text.CHECK_AGAIN: "Check for a reply",
        Text.TRY_AGAIN: "Try again",
        Text.GENERIC: "Something went wrong. Please try again.",
    },
    Language.URDU: {
        Text.TITLE: "ملاقات سے پہلے",
        Text.VISIT: "{doctor} کے ساتھ آپ کی ملاقات: {when}",
        Text.CHOOSE_LANGUAGE: "اپنی زبان منتخب کریں",
        Text.CONSENT_HEADING: "پہلے یہ پڑھ لیں",
        Text.AGREE: "میں متفق ہوں، شروع کریں",
        Text.STARTING: "شروع ہو رہا ہے…",
        Text.CHAT_PLACEHOLDER: "اپنا جواب یہاں لکھیں",
        Text.THINKING: "اسسٹنٹ آپ کا جواب پڑھ رہا ہے…",
        Text.FINISH: "میں نے مکمل کر لیا",
        Text.FINISH_TITLE: "کیا ابھی مکمل کریں؟",
        Text.FINISH_BODY: "اب تک کے آپ کے جوابات آپ کے ڈاکٹر کو بھیج دیے جائیں گے۔ اس کے بعد یہ لنک کام نہیں کرے گا۔",
        Text.YES_FINISH: "ہاں، مکمل کریں",
        Text.NOT_YET: "ابھی نہیں",
        Text.FINISHING: "آپ کے جوابات ڈاکٹر کو بھیجے جا رہے ہیں…",
        Text.MORE_OPTIONS: "مزید اختیارات",
        Text.WITHDRAW: "رک جائیں اور میرے جوابات مٹا دیں",
        Text.WITHDRAW_TITLE: "کیا آپ کے جوابات مٹا دیے جائیں؟",
        Text.WITHDRAW_BODY: (
            "آپ کی رضامندی واپس لے لی جائے گی اور آپ کے تمام جوابات مٹا دیے جائیں گے۔ "
            "آپ ملاقات پر اپنے ڈاکٹر سے بات کر سکتے ہیں۔"
        ),
        Text.YES_WITHDRAW: "ہاں، میرے جوابات مٹا دیں",
        Text.WITHDRAWN: "آپ کے جوابات مٹا دیے گئے ہیں۔ شکریہ۔ آپ یہ صفحہ بند کر سکتے ہیں۔",
        Text.EMERGENCY_TITLE: "کیا آپ کو ابھی مدد چاہیے؟",
        Text.EMERGENCY_BODY: "اگر یہ فوری لگے تو ابھی ایمرجنسی سروس کو کال کریں۔",
        Text.CALL: "{number} پر کال کریں",
        Text.VOICE_HEADING: "بول کر جواب دیں",
        Text.RECORD: "مائیک دبائیں، بولیں، پھر روکیں",
        Text.LISTENING: "آپ کی ریکارڈنگ سنی جا رہی ہے…",
        Text.CHECK_WORDS: "الفاظ دیکھ لیں۔ بھیجنے سے پہلے آپ انہیں درست کر سکتے ہیں۔",
        Text.SEND_VOICE: "یہ جواب بھیجیں",
        Text.THANK_YOU_TITLE: "شکریہ",
        Text.THANK_YOU_BODY: "آپ کے جوابات آپ کے ڈاکٹر کو بھیج دیے گئے ہیں۔ آپ یہ صفحہ بند کر سکتے ہیں۔",
        Text.REFRESH_NOTE: "اگر آپ یہ صفحہ بند یا ریفریش کریں تو اپنا لنک دوبارہ کھول لیں۔",
        Text.NO_LINK: "براہ کرم کلینک کا بھیجا ہوا لنک کھولیں۔",
        Text.LINK_ENDED: (
            "یہ لنک اب فعال نہیں ہے۔ اگر آپ جواب دے چکے ہیں تو مزید کچھ کرنے کی ضرورت نہیں۔ "
            "ورنہ براہ کرم کلینک سے نیا لنک مانگیں۔"
        ),
        Text.BUSY: "آپ کے پچھلے پیغام کا جواب ابھی آ رہا ہے۔ براہ کرم تھوڑا انتظار کریں۔",
        Text.TOO_MANY: "براہ کرم تقریباً {seconds} سیکنڈ انتظار کر کے دوبارہ کوشش کریں۔",
        Text.VOICE_FAILED: "ہم آواز صاف نہیں سن سکے۔ براہ کرم دوبارہ کوشش کریں یا اپنا جواب لکھ دیں۔",
        Text.VOICE_TOO_LONG: "یہ ریکارڈنگ بہت لمبی ہے۔ براہ کرم مختصر جواب دیں یا لکھ دیں۔",
        Text.OFFLINE: "ہم ابھی کلینک کے نظام تک نہیں پہنچ پا رہے۔ براہ کرم تھوڑی دیر بعد کوشش کریں۔",
        Text.SLOW: "اس میں معمول سے زیادہ وقت لگ رہا ہے۔ براہ کرم تھوڑا انتظار کریں، پھر جواب دیکھیں۔",
        Text.CHECK_AGAIN: "جواب دیکھیں",
        Text.TRY_AGAIN: "دوبارہ کوشش کریں",
        Text.GENERIC: "کچھ غلط ہو گیا۔ براہ کرم دوبارہ کوشش کریں۔",
    },
    Language.ROMAN_URDU: {
        Text.TITLE: "Mulaqat se pehle",
        Text.VISIT: "{doctor} ke saath aap ki mulaqat: {when}",
        Text.CHOOSE_LANGUAGE: "Apni zaban chunein",
        Text.CONSENT_HEADING: "Pehle yeh parh lein",
        Text.AGREE: "Main muttafiq hoon, shuru karein",
        Text.STARTING: "Shuru ho raha hai…",
        Text.CHAT_PLACEHOLDER: "Apna jawab yahan likhein",
        Text.THINKING: "Assistant aap ka jawab parh raha hai…",
        Text.FINISH: "Main ne mukammal kar liya",
        Text.FINISH_TITLE: "Kya abhi mukammal karein?",
        Text.FINISH_BODY: (
            "Ab tak ke aap ke jawabat aap ke doctor ko bhej diye jayenge. Us ke baad yeh link kaam nahin karega."
        ),
        Text.YES_FINISH: "Haan, mukammal karein",
        Text.NOT_YET: "Abhi nahin",
        Text.FINISHING: "Aap ke jawabat doctor ko bheje ja rahe hain…",
        Text.MORE_OPTIONS: "Mazeed ikhtiyarat",
        Text.WITHDRAW: "Ruk jayein aur mere jawabat mita dein",
        Text.WITHDRAW_TITLE: "Kya aap ke jawabat mita diye jayein?",
        Text.WITHDRAW_BODY: (
            "Aap ki razamandi wapas le li jaye gi aur aap ke tamam jawabat mita diye jayenge. "
            "Aap mulaqat par apne doctor se baat kar sakte hain."
        ),
        Text.YES_WITHDRAW: "Haan, mere jawabat mita dein",
        Text.WITHDRAWN: "Aap ke jawabat mita diye gaye hain. Shukriya. Aap yeh safha band kar sakte hain.",
        Text.EMERGENCY_TITLE: "Kya aap ko abhi madad chahiye?",
        Text.EMERGENCY_BODY: "Agar yeh fori lagay to abhi emergency service ko call karein.",
        Text.CALL: "{number} par call karein",
        Text.VOICE_HEADING: "Bol kar jawab dein",
        Text.RECORD: "Mic dabayein, bolein, phir rokein",
        Text.LISTENING: "Aap ki recording suni ja rahi hai…",
        Text.CHECK_WORDS: "Alfaaz dekh lein. Bhejne se pehle aap inhein durust kar sakte hain.",
        Text.SEND_VOICE: "Yeh jawab bhejein",
        Text.THANK_YOU_TITLE: "Shukriya",
        Text.THANK_YOU_BODY: "Aap ke jawabat aap ke doctor ko bhej diye gaye hain. Aap yeh safha band kar sakte hain.",
        Text.REFRESH_NOTE: "Agar aap yeh safha band ya refresh karein to apna link dobara khol lein.",
        Text.NO_LINK: "Baraye meharbani clinic ka bheja hua link kholein.",
        Text.LINK_ENDED: (
            "Yeh link ab active nahin hai. Agar aap jawab de chuke hain to mazeed kuch karne ki zaroorat nahin. "
            "Warna baraye meharbani clinic se naya link maangein."
        ),
        Text.BUSY: "Aap ke pichhle paigham ka jawab abhi aa raha hai. Baraye meharbani thora intezar karein.",
        Text.TOO_MANY: "Baraye meharbani taqreeban {seconds} second intezar kar ke dobara koshish karein.",
        Text.VOICE_FAILED: "Hum awaz saaf nahin sun sakay. Baraye meharbani dobara koshish karein ya apna jawab likh dein.",
        Text.VOICE_TOO_LONG: "Yeh recording bohat lambi hai. Baraye meharbani mukhtasar jawab dein ya likh dein.",
        Text.OFFLINE: "Hum abhi clinic ke nizaam tak nahin pohanch pa rahe. Baraye meharbani thori der baad koshish karein.",
        Text.SLOW: "Is mein maamool se zyada waqt lag raha hai. Baraye meharbani thora intezar karein, phir jawab dekhein.",
        Text.CHECK_AGAIN: "Jawab dekhein",
        Text.TRY_AGAIN: "Dobara koshish karein",
        Text.GENERIC: "Kuch ghalat ho gaya. Baraye meharbani dobara koshish karein.",
    },
}

DEFAULT_WAIT_SECONDS = 30

# Which sentence explains each backend error code to a patient
ERROR_TEXTS: dict[str, Text] = {
    "intake_link_invalid": Text.LINK_ENDED,
    "consent_required": Text.LINK_ENDED,
    "turn_in_progress": Text.BUSY,
    "too_many_requests": Text.TOO_MANY,
    "audio_invalid": Text.VOICE_FAILED,
    "voice_not_understood": Text.VOICE_FAILED,
    "voice_unavailable": Text.VOICE_FAILED,
    "audio_too_large": Text.VOICE_TOO_LONG,
    "service_unavailable": Text.OFFLINE,
    CONNECTION_FAILED: Text.OFFLINE,
    TIMED_OUT: Text.SLOW,
}


def as_language(code: str | None) -> Language:
    """The language for a code, English when the code is missing or unknown."""
    try:
        return Language(code)
    except ValueError:
        return Language.ENGLISH


def text(language: Language, key: Text, **values: str) -> str:
    """One sentence in the patient's language, with its placeholders filled in."""
    sentence = TEXTS[language][key]
    return sentence.format(**values) if values else sentence


def error_text(language: Language, error: ApiError) -> str:
    """The patient's sentence for a failed call (never the technical details)."""
    key = ERROR_TEXTS.get(error.code, Text.GENERIC)
    if key is Text.TOO_MANY:
        return text(language, key, seconds=str(error.retry_after or DEFAULT_WAIT_SECONDS))
    return text(language, key)
