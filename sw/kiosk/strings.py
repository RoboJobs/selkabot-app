# ruff: noqa: E501  (long terms text lines read better unbroken)
"""Every text on the customer screen, in Korean and English, and the terms of use.

`text(key, lang)` looks a text up. Korean is the default language; the English
texts are direct translations. TERMS_VERSION is stored with every consent, so
change it whenever the terms text changes.
"""

from __future__ import annotations

from dataclasses import dataclass

KO = "ko"
EN = "en"
LANGUAGES = (KO, EN)
TERMS_VERSION = "2026-12-v1"

TEXTS: dict[str, dict[str, str]] = {
    "language_button": {KO: "English", EN: "한국어"},
    "welcome_title": {
        KO: "로봇 카메라로 나만의 영상을 만들어 보세요",
        EN: "Make your own video with a robot camera",
    },
    "welcome_sub": {KO: "셀카봇 SELKABOT", EN: "SELKABOT"},
    "recording_title": {
        KO: "촬영 중이에요!",
        EN: "We're filming!",
    },
    "recording_sub": {KO: "로봇을 바라봐 주세요", EN: "Look at the robot"},
    "terms_title": {
        KO: "촬영 영상 및 개인정보 이용 약관",
        EN: "Terms of use for your video and personal data",
    },
    "terms_company": {
        KO: f"주식회사 로보잡 · 약관 버전 {TERMS_VERSION}",
        EN: f"Robojob Co., Ltd. · Terms version {TERMS_VERSION}",
    },
    "terms_intro": {
        KO: "영상을 받으시려면 아래 필수 항목에 동의해 주세요.",
        EN: "Please agree to the required items to receive your video.",
    },
    "required": {KO: "[필수]", EN: "[Required]"},
    "optional": {KO: "[선택]", EN: "[Optional]"},
    "details_show": {KO: "자세히 보기 ▼", EN: "Details ▼"},
    "details_hide": {KO: "접기 ▲", EN: "Hide ▲"},
    "agree_all": {KO: "모두 동의합니다", EN: "I agree to all"},
    "agree_continue": {KO: "동의하고 계속", EN: "Agree and continue"},
    "decline": {KO: "동의하지 않음", EN: "I don't agree"},
    "declined_title": {
        KO: "영상은 업로드되지 않으며,\nQR 코드가 제공되지 않아요",
        EN: "Your video will not be uploaded,\nand no QR code will be given",
    },
    "declined_sub": {
        KO: "그래도 짧은 설문에 참여해 주시면 큰 도움이 돼요.",
        EN: "Answering a short survey would still help us a lot.",
    },
    "declined_back": {KO: "돌아가기", EN: "Go back"},
    "declined_survey": {KO: "설문만 참여하기", EN: "Answer the survey"},
    "skip": {KO: "건너뛰기", EN: "Skip"},
    "back": {KO: "◀ 이전", EN: "◀ Back"},
    "keypad_unit": {KO: "원", EN: "won"},
    "keypad_ok": {KO: "확인", EN: "OK"},
    "keypad_title": {KO: "금액을 입력해 주세요", EN: "Enter an amount"},
    "contact_email": {KO: "이메일", EN: "Email"},
    "contact_instagram": {KO: "인스타그램", EN: "Instagram"},
    "contact_save": {KO: "저장", EN: "Save"},
    "contact_consent": {
        KO: "[선택] 연락처(이메일 또는 인스타그램) 수집·이용에 동의합니다 "
        "(소식 안내·도입 상담, 1년 보관)",
        EN: "[Optional] I agree to the collection and use of my email or Instagram "
        "(news and sales contact, kept 1 year)",
    },
    "contact_invalid": {
        KO: "이메일 또는 인스타그램 계정을 확인해 주세요",
        EN: "Please check the email or Instagram account",
    },
    "wait_title": {KO: "영상을 준비하고 있어요…", EN: "Preparing your video…"},
    "wait_sub": {KO: "잠시만 기다려 주세요", EN: "Just a moment"},
    "qr_title": {
        KO: "휴대폰 카메라로 QR을 스캔하세요",
        EN: "Scan the QR code with your phone camera",
    },
    "qr_sub": {
        KO: "영상이 올라가는 데 1~2분 걸릴 수 있어요. 링크는 7일 동안 유효해요.",
        EN: "The video may take 1-2 minutes to appear. The link works for 7 days.",
    },
    "qr_done": {KO: "완료", EN: "Done"},
    "no_video_title": {
        KO: "죄송해요, 이번 영상은 준비하지 못했어요",
        EN: "Sorry, we couldn't prepare this video",
    },
    "no_video_sub": {
        KO: "현장 직원에게 말씀해 주세요.",
        EN: "Please tell a staff member.",
    },
    "thanks_title": {KO: "감사합니다!", EN: "Thank you!"},
    "thanks_sub": {
        KO: "인스타그램·페이스북 @selkabot 을 팔로우해 주세요",
        EN: "Follow @selkabot on Instagram and Facebook",
    },
}


def text(key: str, lang: str) -> str:
    entry = TEXTS[key]
    return entry.get(lang) or entry[KO]


@dataclass(frozen=True)
class TermsItem:
    """One consent item (with a checkbox), or a notice (no checkbox) when key is None."""

    key: str | None
    required: bool
    title: dict[str, str]
    details: dict[str, list[str]]


TERMS: tuple[TermsItem, ...] = (
    TermsItem(
        key="recording",
        required=True,
        title={
            KO: "1. 영상 촬영 및 개인정보 수집·이용 동의",
            EN: "1. Consent to filming and to the collection and use of personal data",
        },
        details={
            KO: [
                "수집 항목: 로봇 카메라와 삼각대 카메라로 촬영된 영상(얼굴 등 외모, "
                "음성 포함), 촬영 일시",
                "이용 목적: 영상 편집 및 QR 코드를 통한 다운로드 제공",
                "보유 기간: 다운로드 서버에서는 업로드 후 7일이 지나면 자동 삭제됩니다. "
                "촬영 장비의 원본은 7일 이내에 삭제됩니다. 단, 4번에 동의하신 경우 "
                "동의를 철회하실 때까지 보관합니다.",
                "동의를 거부하실 수 있습니다. 거부하시면 영상은 업로드되지 않고 QR "
                "코드가 제공되지 않으며, 원본은 위 기간 내에 삭제됩니다.",
            ],
            EN: [
                "Collected: the video filmed by the robot camera and the tripod camera "
                "(including your face, appearance and voice), and the time of filming",
                "Purpose: editing the video and letting you download it with a QR code",
                "Retention: deleted automatically from the download server 7 days after "
                "upload. The originals on our equipment are deleted within 7 days, "
                "unless you agree to item 4, in which case they are kept until you "
                "withdraw that consent.",
                "You may refuse. If you do, the video is not uploaded, no QR code is "
                "given, and the original is deleted within the period above.",
            ],
        },
    ),
    TermsItem(
        key="overseas_transfer",
        required=True,
        title={
            KO: "2. 개인정보 국외 이전 및 처리 위탁 동의",
            EN: "2. Consent to transfer abroad and to outsourced processing",
        },
        details={
            KO: [
                "이전받는 자: Cloudflare, Inc. (영상 저장·다운로드 서버, Cloudflare R2), "
                "연락처 privacy@cloudflare.com",
                "이전 국가: 미국 등 Cloudflare 데이터센터 소재 국가",
                "이전 일시·방법: 촬영 직후 인터넷(암호화 전송)을 통해 전송",
                "이전 항목: 편집된 촬영 영상",
                "보유 기간: 업로드 후 7일",
                "QR 코드의 다운로드 링크는 링크를 가진 누구나 열 수 있으니 공유에 "
                "유의해 주세요.",
                "거부하시면 QR 다운로드를 이용하실 수 없습니다.",
            ],
            EN: [
                "Recipient: Cloudflare, Inc. (video storage and download server, "
                "Cloudflare R2), contact privacy@cloudflare.com",
                "Countries: the United States and other countries with Cloudflare "
                "data centers",
                "When and how: right after filming, over the internet (encrypted)",
                "Transferred: the edited video",
                "Retention: 7 days after upload",
                "Anyone who has the download link in the QR code can open it, so "
                "please share it with care.",
                "If you refuse, the QR download is not available.",
            ],
        },
    ),
    TermsItem(
        key="age_14",
        required=True,
        title={
            KO: "3. 만 14세 이상 확인",
            EN: "3. Age 14 or older",
        },
        details={
            KO: ["만 14세 이상이거나, 법정대리인(보호자)이 함께 있으며 동의합니다."],
            EN: [
                "I am 14 or older, or my legal guardian is here with me and agrees.",
            ],
        },
    ),
    TermsItem(
        key="sns",
        required=False,
        title={
            KO: "4. 영상의 SNS 및 홍보 활용 동의",
            EN: "4. Consent to use the video on social media and in promotion",
        },
        details={
            KO: [
                "이용 목적: 주식회사 로보잡 공식 SNS(인스타그램·페이스북 @selkabot, "
                "틱톡, 유튜브 등) 게시, 홍보물 및 사업·투자 소개 자료",
                "이용 항목: 편집된 촬영 영상 (이름 등 다른 정보는 함께 공개하지 "
                "않습니다)",
                "보유 기간: 동의 철회 시까지. 요청하시면 지체 없이 게시물을 내리고 "
                "영상을 삭제합니다.",
                "동의하지 않으셔도 영상 다운로드에는 아무런 영향이 없습니다.",
            ],
            EN: [
                "Purpose: posts on Robojob Co., Ltd.'s official social media "
                "(Instagram and Facebook @selkabot, TikTok, YouTube, etc.), promotional "
                "material, and business and investor presentations",
                "Used: the edited video (no name or other details are published with "
                "it)",
                "Retention: until you withdraw consent. On request, we promptly take "
                "the posts down and delete the video.",
                "Refusing does not affect your video download in any way.",
            ],
        },
    ),
    TermsItem(
        key="contact",
        required=False,
        title={
            KO: "5. 연락처(이메일 또는 인스타그램) 수집·이용 동의",
            EN: "5. Consent to collect and use your email or Instagram",
        },
        details={
            KO: [
                "수집 항목: 이메일 주소 또는 인스타그램 계정 (설문 마지막에 직접 "
                "입력하신 경우에만)",
                "이용 목적: 이벤트·신규 서비스 소식 안내, 설문 관련 문의, 도입 상담 "
                "연락",
                "보유 기간: 수집일로부터 1년 또는 동의 철회 시까지",
                "동의하지 않으셔도 서비스 이용에 영향이 없습니다.",
            ],
            EN: [
                "Collected: your email address or Instagram account (only if you enter "
                "it at the end of the survey)",
                "Purpose: news about events and new services, questions about the "
                "survey, and sales contact",
                "Retention: 1 year from collection, or until you withdraw consent",
                "Refusing does not affect the service.",
            ],
        },
    ),
    TermsItem(
        key=None,
        required=False,
        title={KO: "설문 응답 안내", EN: "About the survey"},
        details={
            KO: [
                "설문 응답은 서비스 개선과 통계·사업 분석에 사용되며, 투자자·협력사에는 "
                "개인을 알아볼 수 없는 통계 형태로만 제공됩니다.",
            ],
            EN: [
                "Survey answers are used to improve the service and for statistics and "
                "business analysis. Investors and partners only receive statistics "
                "that cannot identify you.",
            ],
        },
    ),
    TermsItem(
        key=None,
        required=False,
        title={KO: "이용자의 권리", EN: "Your rights"},
        details={
            KO: [
                "언제든지 개인정보의 열람·정정·삭제·처리정지와 동의 철회를 요청하실 수 "
                "있습니다. 요청 시 촬영 일시를 알려 주시면 빠르게 찾아 처리해 드립니다.",
            ],
            EN: [
                "You may at any time ask to see, correct or delete your personal data, "
                "to stop its processing, or to withdraw consent. Tell us the time of "
                "filming and we will find it quickly.",
            ],
        },
    ),
    TermsItem(
        key=None,
        required=False,
        title={KO: "촬영 및 안전 안내", EN: "Filming and safety"},
        details={
            KO: [
                "촬영 중에는 표시된 위치에 서 계시고, 로봇에 손을 대거나 가까이 다가가지 "
                "마세요. 현장 직원의 안내를 따라 주세요.",
                "다운로드한 영상은 개인적 용도로 자유롭게 이용하실 수 있습니다. 영상에 "
                "함께 찍힌 다른 사람의 초상권을 존중해 주세요.",
            ],
            EN: [
                "During filming, stay in the marked area and do not touch or approach "
                "the robot. Please follow the staff's instructions.",
                "You may use the downloaded video freely for personal purposes. Please "
                "respect the portrait rights of others who appear in it.",
            ],
        },
    ),
    TermsItem(
        key=None,
        required=False,
        title={KO: "개인정보 보호책임자 및 문의", EN: "Privacy officer and contact"},
        details={
            KO: [
                "주식회사 로보잡 · 이메일 hello@selkabot.com · 인스타그램/페이스북 "
                "@selkabot",
            ],
            EN: [
                "Robojob Co., Ltd. · Email hello@selkabot.com · Instagram/Facebook "
                "@selkabot",
            ],
        },
    ),
)

CONSENT_KEYS: tuple[str, ...] = tuple(i.key for i in TERMS if i.key is not None)
REQUIRED_KEYS: tuple[str, ...] = tuple(
    i.key for i in TERMS if i.key is not None and i.required
)


def required_accepted(consent: dict[str, bool]) -> bool:
    return all(consent.get(key) for key in REQUIRED_KEYS)
