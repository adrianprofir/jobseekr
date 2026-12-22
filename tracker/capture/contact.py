"""Find the person to contact about a job, and how to reach them, in the ad itself.

Deterministic and deliberately cautious, for Danish and English ads. A name,
address or number is only taken from a passage that tells the reader to get in
touch ("Questions? Contact ...", "Yderligere oplysninger fås hos ..."), so that
an address in a footer, a privacy notice or a support line is not mistaken for
a contact. When in doubt the field is left empty; the user can type it.
"""

import re
from dataclasses import dataclass

MAX_TEXT_CHARS = 50_000
NAME_MAX_CHARS = 200
EMAIL_MAX_CHARS = 254
PHONE_MAX_CHARS = 100
OTHER_MAX_CHARS = 500


@dataclass(frozen=True)
class Contact:
    name: str = ""
    email: str = ""
    phone: str = ""
    # Anything else the ad offers: a LinkedIn profile, a booking link, when to call.
    other: str = ""

    def __bool__(self):
        return bool(self.name or self.email or self.phone or self.other)

    def conflicts_with(self, *, name="", email="", phone=""):
        """True if these details belong to someone else than this contact."""
        if self.name and name:
            return not same_person(self.name, name)
        if self.email and email and self.email.casefold() != email.casefold():
            return True
        return bool(self.phone and phone and _digits(self.phone) != _digits(phone))

    def completed_by(self, other):
        """Fill this contact's gaps from another source, unless it names someone else."""
        if self.conflicts_with(name=other.name, email=other.email, phone=other.phone):
            return self
        return Contact(
            name=self.name or other.name,
            email=self.email or other.email,
            phone=self.phone or other.phone,
            other=self.other or other.other,
        )


def same_person(first, second):
    """ "Mette Holm" and "Mette" are the same person as far as an ad goes."""
    one = set(first.casefold().split())
    two = set(second.casefold().split())
    return one <= two or two <= one


def _digits(value):
    digits = re.sub(r"\D", "", value)
    return digits[-8:]


# --- Text ------------------------------------------------------------------

# Markdown links, as the saved ad copy has them.
MARKDOWN_LINK = re.compile(r"\[([^\[\]\n]{0,300})\]\(([^()\s]{1,1000})\)")
BOOKING_HOSTS = r"calendly\.com|cal\.com|meetings\.hubspot\.com|outlook\.office(?:365)?\.com/book"
LINKEDIN_PROFILE = re.compile(
    r"(?<![\w./-])(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/in/[\w%-]+/?", re.I
)
BOOKING_LINK = re.compile(rf"https?://(?:www\.)?(?:{BOOKING_HOSTS})[^\s<>()\"']*", re.I)

# The look-behind anchors the match to the start of the local part, which keeps
# the search linear on hostile input.
EMAIL = re.compile(
    r"(?<![\w.+-])[\w+-]+(?:\.[\w+-]+)*@[\w-]{1,63}(?:\.[\w-]{1,63})*\.[^\W\d_]{2,24}(?![\w-])"
)
# A run of digits and separators; `_phones` decides whether it is a phone number.
PHONE_CANDIDATE = re.compile(r"(?<![\w+/.,:-])(?:\+\s?)?(?:\(\+?\d{1,4}\)\s?)?\d(?:[ .-]?\d){6,16}")
PHONE_CUE = re.compile(
    r"(?i)(?:\b(?:tlf|telefon(?:nr|nummer)?|phone|tel|mobil(?:e|nr)?|mob|cell|direct|direkte|"
    r"call|ring|ringe|nr|nummer|number|sms)\b|\b(?:on|at|på)\b|☎|📞)[\s.:()]*$"
)
NOT_A_PHONE_CUE = re.compile(
    r"(?i)\b(?:cvr|vat|ean|ref(?:erence)?|id|job|case|sag)(?:[ .-]*(?:no|nr|number|nummer))?"
    r"\b[\s.:#-]*$"
)

ABBREVIATIONS = (
    "tlf", "tel", "telf", "nr", "ca", "kl", "bl.a", "f.eks", "fx", "e.g", "i.e", "mr", "mrs",
    "ms", "dr", "mob", "evt", "inkl", "vedr", "att",
)  # fmt: skip
SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+(?=[\"'(]?[A-ZÆØÅÄÖÜÉ])")


@dataclass
class Sentence:
    text: str
    block: int
    line: int


def _keep_link_target(match):
    """A link's text, plus its address when that is a way to reach someone."""
    label, target = match[1], match[2]
    for scheme in ("mailto:", "tel:"):
        if target.lower().startswith(scheme):
            value = target[len(scheme) :].split("?")[0].replace("%20", " ")
            already = _digits(value) == _digits(label) if scheme == "tel:" else value in label
            return label if already and value else f"{label} {value}"
    if LINKEDIN_PROFILE.match(target) or BOOKING_LINK.match(target):
        return target if label == target else f"{label} {target}"
    return label


def _plain_lines(text):
    """The ad as (block number, line) pairs without Markdown markup."""
    text = text[:MAX_TEXT_CHARS].replace("\r\n", "\n").replace("\xa0", " ")
    text = MARKDOWN_LINK.sub(_keep_link_target, text)
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|])", r"\1", text)
    text = text.replace("**", "")
    block, started = 0, False
    lines = []
    for line in text.split("\n"):
        heading = re.match(r"\s*#{1,6}\s", line)
        line = re.sub(r"^\s*(?:#{1,6}|[-*+•]|>)\s+", "", line)
        line = " ".join(line.strip().strip("*").split())
        if not line or heading:
            block += started
            started = False
        if line:
            lines.append((block, line))
            started = True
    return lines


def _sentences(text):
    sentences = []
    for number, (block, line) in enumerate(_plain_lines(text)):
        parts = []
        for part in SENTENCE_BREAK.split(line):
            if parts:
                last = parts[-1].rsplit(" ", 1)[-1].rstrip(".").lower().lstrip("(")
                if last in ABBREVIATIONS or re.fullmatch(r"[^\W\d_]", last):
                    parts[-1] = f"{parts[-1]} {part}"
                    continue
            parts.append(part)
        sentences.extend(Sentence(part, block, number) for part in parts)
    return sentences


# --- Which sentences invite the reader to get in touch ---------------------

LABEL = re.compile(
    r"(?i)^(?:contact(?: persons?| information| details| info)?|kontakt(?:personer|person|"
    r"oplysninger|info)?|yderligere (?:oplysninger|information)|questions|spørgsmål|"
    r"hiring manager|(?:have )?any questions|har du spørgsmål)\s*(?:[:?–-]|$)"
)
PERSON_LABEL = re.compile(r"(?i)^(?:contact persons?|kontaktpersone?r?|hiring manager)\b")
CONTACT_VERB = re.compile(
    r"(?i)\b(?:contact(?!\s+with)|kontakte?(?!\s+med)|kontakter du|reach(?:ing)? out|"
    r"get in touch|in touch with|give .{1,40}?\ba (?:call|ring)|call(?= (?!for ))|"
    r"ring(?:e)?(?= )|"
    r"skriv(?:e)?(?= (?:til|en))|write(?= (?:to|me|us))|send .{0,30}?\b(?:mail|message|sms)|"
    r"henvend\w*|tag fat (?:i|på)|fange[sr]?|træffes|fås (?:ved|hos)|oplyses (?:ved|af|hos)|"
    r"e-?mail(?= [A-ZÆØÅ]))"
)
QUESTION = re.compile(
    r"(?i)\b(?:questions?|spørgsmål|(?:more|further|additional) (?:information|details|info)|"
    r"(?:yderligere|nærmere) (?:oplysninger|information|info)|(?:hear|know|learn) more|"
    r"(?:høre|vide|hør) (?:mere|nærmere)|talk about the (?:position|role|job)|"
    r"(?:tale|snakke) om (?:stillingen|jobbet)|curious about the (?:position|role|job))\b"
)
# Sentences about something other than the job: never a source of contacts.
NOT_ABOUT_THE_JOB = re.compile(
    r"(?i)\b(?:personal (?:data|information)|persondata\w*|personoplysning\w*|privacy|gdpr|"
    r"data protection|databeskyttelse\w*|cookies?|technical (?:problems?|issues?|difficult\w+|"
    r"support)|tekniske? (?:problem\w*|support|vanskeligheder)|it-support|problems? (?:with|"
    r"applying)|problemer med at|phishing|scams?|fraud\w*|accommodations?|disabilit\w+|"
    r"unsolicited|staffing agenc\w+|recruitment agenc\w+|press (?:enquir|inquir)\w+)"
)
APPLY_INSTRUCTION = re.compile(
    r"(?i)\b(?:send (?:us )?(?:your |din |dit )?(?:application|cv|resume|ansøgning)|"
    r"apply (?:to|via|by|at|online|now|here)|søg (?:stillingen|jobbet))\b"
)
PRONOUN = re.compile(r"(?i)\b(?:her|him|them|hende|ham)\b")


def _is_cue(text):
    if NOT_ABOUT_THE_JOB.search(text):
        return False
    return bool(LABEL.match(text) or CONTACT_VERB.search(text) or QUESTION.search(text))


def _is_detail_line(sentence):
    """A short line of a signature block: a name, a title, a number or an address."""
    text = sentence.text
    return len(text) <= 90 and bool(
        EMAIL.search(text)
        or PHONE_CANDIDATE.search(text)
        or LINKEDIN_PROFILE.search(text)
        or (not text.endswith((".", "!")) and len(text.split()) <= 7)
    )


def _passage(sentences, start):
    """The indexes of the sentences that belong to the invitation at `start`."""
    cue = sentences[start]
    indexes = [start]
    if start and PRONOUN.search(cue.text) and sentences[start - 1].block == cue.block:
        indexes.insert(0, start - 1)
    for index in range(start + 1, min(start + 7, len(sentences))):
        sentence = sentences[index]
        if NOT_ABOUT_THE_JOB.search(sentence.text) or APPLY_INSTRUCTION.search(sentence.text):
            break
        same_block = sentence.block == cue.block and index - start <= 3
        # Signature blocks: the name, title and numbers on lines of their own.
        if not (same_block or _is_detail_line(sentence)):
            break
        indexes.append(index)
    return indexes


# --- Names -----------------------------------------------------------------

UPPER = "A-ZÆØÅÄÖÜÉÈÁÍÓÚÑÇ"
LOWER = "a-zæøåäöüéèêáàíóúñçß"
NAME_PART = rf"(?:[{UPPER}]['’])?[{UPPER}][{LOWER}]+(?:[-'’][{UPPER}]?[{LOWER}]+)*"
NAME = re.compile(
    rf"(?<![\w@.+/-]){NAME_PART}"
    rf"(?: (?:(?:van|von|de|der|den|da|af|le|la|del|di) )*(?:[{UPPER}]\. ?)?{NAME_PART}){{0,4}}"
    r"(?![\w@]|\.\w)"
)
# Capitalised words that are not part of a person's name: the start of a
# sentence, job titles, departments, places, days and months.
NOT_NAMES = frozenset(
    re.findall(
        r"\S+",
        """
    a about all also an and any apply are as ask at be before best call can candidate careers
    ceo cfo chief click company contact contacting cto cv data dear department deputy design
    developer development digital director do email engineer engineering feel finance find for
    from further get group have head hello hi hiring how hr if in information interested is it
    job join kind lead leader learn mail manager marketing me mobile more mr mrs ms our
    partner people phone platform please position principal product project questions reach
    read recruiter recruitment regards role sales section see send senior software
    specialist talent team tech tel thanks the then there this to us vice president we what
    when who with write you your hiring officer owner staff consultant architect analyst
    assistant associate docent lecturer lektor postdoc prof professor teamlead

    afdeling afdelingen alle ansøg ansøgning ansøgningen ansøgningsfrist at bliv de dem den
    der det din dine dit du eller en er et for fra få gruppe gruppen har hej her hos hvad
    hvem hvis hvor i ikke jeg jer job jobbet kan kontakt kontakte kontaktperson læs med mere
    mobil nærmere og om oplysninger os på ring se send skriv spørgsmål stillingen så søg tak
    team tid tiden til tlf telefon udvikling venlig venligst vi vil vores yderligere

    monday tuesday wednesday thursday friday saturday sunday january february march april may
    june july august september october november december mandag tirsdag onsdag torsdag fredag
    lørdag søndag januar februar marts maj juni juli oktober

    denmark danmark copenhagen københavn aarhus århus odense aalborg roskilde esbjerg kolding
    vejle horsens randers herning lyngby ballerup

    linkedin teams whatsapp sms jobindex teamtailor emply indeed
    """,
    )
)
# Danish job titles are compounds: "udviklingschef", "teamleder", "projektansvarlig".
TITLE_ENDING = re.compile(
    r"(?i)(?:chef|chefen|leder|lederen|ansvarlig|konsulent|direktør|manager|officer|"
    r"udvikler|ingeniør|specialist|koordinator|partner|afdeling|gruppe|vej|gade|allé|"
    r"road|street)$"
)
COMPANY_SUFFIX = re.compile(r"^\s*(?:ApS\b|A/S\b|Group\b|Inc\b|Ltd\b|GmbH\b|AB\b)")

# What may stand right before a name, apart from the job title.
ANCHOR = re.compile(
    r"(?i)(?:\b(?:contact(?: persons?| is)?|kontakte?(?:personer?)?|reach(?:ing)? out to|"
    r"get in touch with|in touch with|call|give|ring(?:e)?(?: til| på)?|skriv(?:e)? til|"
    r"write to|e-?mail|ask|spørg|tag fat (?:i|på)|henvend(?:e)? (?:dig |jer )?til|"
    r"hos|ved|manager|af)\b|"
    r"^(?:questions|spørgsmål)\b\??)\s*[:–-]?"
)
# What may stand right after a name.
FOLLOWED_BY_CHANNEL = re.compile(
    r"(?i)^\s*(?:[,|(–-]\s*[^,|()0-9@]{0,60}?[,|)–-]?\s*)??"
    r"(?:(?:on|at|på|via|per)\b\s*)?"
    r"(?:(?:tlf|tel|telefon|phone|mobil|mobile|e-?mail|mail)\b|\+?\d[\d ]{6}|[\w+.-]+@)"
)
FOLLOWED_BY_ANSWER = re.compile(
    r"(?i)^\s*(?:[,(][^,()]{0,60}[,)]\s*)?"
    r"(?:(?:will|can|is|would|vil|kan|er|står)\b.{0,30}?"
    r"(?:answer|happy|glad|ready|svare|besvare|fortælle|klar|hear)|answers|besvarer|svarer)"
)


@dataclass
class Name:
    text: str
    index: int  # sentence
    start: int
    end: int


def _is_name_word(word):
    return word.casefold() not in NOT_NAMES and not TITLE_ENDING.search(word)


def _name_runs(text):
    """Capitalised word sequences in a sentence, split at words that are not names."""
    for match in NAME.finditer(text):
        run = []
        for word in re.finditer(r"\S+", match[0]):
            if _is_name_word(word[0]):
                run.append(word)
                continue
            if run:
                yield match.start() + run[0].start(), match.start() + run[-1].end()
            run = []
        if run and not COMPANY_SUFFIX.match(text[match.end() :]):
            yield match.start() + run[0].start(), match.start() + run[-1].end()


def _anchored(text, start):
    """True if only a job title separates the name from "contact", "ring til" and the like."""
    before = text[max(0, start - 120) : start]
    anchors = list(ANCHOR.finditer(before))
    if not anchors:
        return False
    gap = before[anchors[-1].end() :]
    if re.search(r"[.!?;:@\d]", gap):
        return False
    words = re.findall(r"[^\s,()/&|–-]+", gap)
    return len(words) <= 8 and all(word[0].islower() or not _is_name_word(word) for word in words)


def _local_matches(name, local):
    """True if the address's local part is made from the name ("mette.holm", "mho")."""
    parts = [_fold(part) for part in re.split(r"[\s'’-]+", name) if part]
    local = _fold(local)
    letters = re.sub(r"[^a-z]", "", local)
    if not parts or len(letters) < 2:
        return False
    first, last = parts[0], parts[-1]
    words = re.split(r"[^a-z]+", local)
    if first in words or (len(last) > 2 and last in words):
        return True
    if len(parts) == 1:
        return letters == first
    return letters in {
        first + last,
        first[0] + last,
        first + last[0],
        "".join(part[0] for part in parts),
    }


def _fold(value):
    value = value.casefold()
    for letter, plain in (("æ", "ae"), ("ø", "oe"), ("å", "aa"), ("é", "e"), ("ö", "oe")):
        value = value.replace(letter, plain)
    return value


def _names(sentences, indexes, company, emails):
    """The people the passage names, in order."""
    company_words = set(company.casefold().split())
    found = []
    for index in indexes:
        text = sentences[index].text
        for start, end in _name_runs(text):
            name = text[start:end]
            words = name.casefold().split()
            if company_words and set(words) <= company_words:
                continue
            anchored = _anchored(text, start)
            channel = bool(FOLLOWED_BY_CHANNEL.match(text[end : end + 120]))
            by_email = any(_local_matches(name, email.split("@")[0]) for email in emails)
            if len(words) == 1:
                accepted = by_email or (anchored and channel)
            else:
                whole_line = start == 0 and bool(
                    re.fullmatch(r"\s*(?:[,|–-]\s*[^.!?]{0,60})?", text[end:])
                )
                accepted = (
                    anchored
                    or channel
                    or by_email
                    or whole_line
                    or bool(FOLLOWED_BY_ANSWER.match(text[end : end + 120]))
                )
            if accepted:
                found.append(Name(name, index, start, end))
    return found


# --- Channels --------------------------------------------------------------

NEVER_EMAILS = re.compile(
    r"(?i)^(?:no[._-]?reply|do[._-]?not[._-]?reply|privacy|gdpr|dpo|data[._-]?protection|"
    r"databeskyttelse|persondata|support|it[._-]?support|helpdesk|webmaster|abuse|"
    r"accommodations?|unsubscribe|newsletter)(?:[._+-].*)?$"
)
GENERIC_EMAILS = re.compile(
    r"(?i)^(?:jobs?|careers?|karriere|hr|recruit(?:ment|ing|er)?|rekruttering|talent|info|"
    r"kontakt|contact|mail|post|hello|hej|office|apply|applications?|ansoegning|people|admin|"
    r"team|sales|marketing|press)(?:[._+-].*)?$"
)


def _phones(text):
    for match in PHONE_CANDIDATE.finditer(text):
        number = match[0].strip()
        digits = re.sub(r"\D", "", number)
        before = text[max(0, match.start() - 30) : match.start()]
        if not 8 <= len(digits) <= 15 or NOT_A_PHONE_CUE.search(before):
            continue
        if re.match(r"[ .-]?(?:kr\b|dkk\b|eur\b|%)", text[match.end() :], re.I):
            continue
        if re.fullmatch(r"(?:19|20)\d\d[ .-]+(?:19|20)\d\d|\d{1,2}[.-]\d{1,2}[.-]\d{4}", number):
            continue
        # A bare run of digits needs a word such as "tlf." or "call ... on" before it.
        grouped = re.fullmatch(r"\d\d(?: \d\d){3}|\d{4} \d{4}", number)
        if number.startswith(("+", "(")) or grouped or PHONE_CUE.search(before):
            yield match.start(), number


@dataclass
class Found:
    value: str
    index: int  # sentence
    start: int


def _channels(sentences, indexes, pattern):
    return [
        Found(match[0].rstrip(".,;:"), index, match.start())
        for index in indexes
        for match in pattern.finditer(sentences[index].text)
    ]


def _belonging(found, names):
    """The channels that are not listed under another person than the first one."""
    if not names:
        return found
    first = names[0]
    others = [name for name in names[1:] if not same_person(name.text, first.text)]
    if not others:
        return found
    end = (others[0].index, others[0].start)
    return [item for item in found if (item.index, item.start) < end]


def _extra(sentences, indexes, links):
    """Links, and the sentences that say when or how else to get in touch."""
    notes = list(links)
    for index in indexes:
        text = sentences[index].text
        if NOT_ABOUT_THE_JOB.search(text):
            continue
        how = re.search(r"(?i)\b(?:sms|whatsapp|teams(?= (?:call|chat|meeting|møde)))\b", text)
        if not links and re.search(r"(?i)\blinkedin\b", text) and CONTACT_VERB.search(text):
            how = True
        when = re.search(
            r"(?i)\b(?:(?:between|mellem) (?:kl\.? ?)?\d|kl\.? ?\d|mondays?|tuesdays?|"
            r"wednesdays?|thursdays?|fridays?|mandage?|tirsdage?|onsdage?|torsdage?|fredage?|"
            r"(?:before|after|from|fra|efter|inden|før) \d{1,2}(?:[.:]\d\d)? ?(?:am|pm|o'clock)?"
            r"(?=$|[ .,)]))",
            text,
        )
        reachable = CONTACT_VERB.search(text) or PHONE_CANDIDATE.search(text)
        if how or (when and reachable and not APPLY_INSTRUCTION.search(text)):
            notes.append(text)
    return _clip(" · ".join(dict.fromkeys(notes)), OTHER_MAX_CHARS)


def _clip(value, limit):
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


# --- One passage -----------------------------------------------------------


def _read_passage(sentences, start, company, all_emails):
    indexes = _passage(sentences, start)
    emails = [f for f in _channels(sentences, indexes, EMAIL) if len(f.value) <= EMAIL_MAX_CHARS]
    emails = [f for f in emails if not NEVER_EMAILS.match(f.value.split("@")[0])]
    names = _names(sentences, indexes, company, [f.value for f in emails] + all_emails)
    phones = [
        Found(number, index, position)
        for index in indexes
        for position, number in _phones(sentences[index].text)
    ]
    links = _channels(sentences, indexes, LINKEDIN_PROFILE)
    links += _channels(sentences, indexes, BOOKING_LINK)

    cue = sentences[start].text
    invited = bool(PERSON_LABEL.match(cue) or (QUESTION.search(cue) and CONTACT_VERB.search(cue)))
    if not (emails or phones or links or invited):
        return Contact()

    name = names[0].text if names else ""
    mine = _belonging(emails, names)
    email = ""
    if name:
        matching = [f.value for f in mine if _local_matches(name, f.value.split("@")[0])]
        matching += [e for e in all_emails if _local_matches(name, e.split("@")[0])]
        email = next(iter(matching), "")
    if not email:
        personal = [f.value for f in mine if not GENERIC_EMAILS.match(f.value.split("@")[0])]
        # A shared mailbox only counts when the sentence offering it invites contact.
        offered = [f.value for f in mine if _is_cue(sentences[f.index].text)]
        email = next(iter(personal or offered), "")

    links = [f.value for f in _belonging(links, names)]
    phones = _belonging(phones, names)
    phone = _clip(phones[0].value, PHONE_MAX_CHARS) if phones else ""
    other = _extra(sentences, indexes, links) if (name or email or phone or links) else ""
    return Contact(_clip(name, NAME_MAX_CHARS), email, phone, other)


def find_contact(text, company=""):
    """The first contact the ad invites the reader to get in touch with, or an empty one."""
    if not isinstance(text, str) or not text.strip():
        return Contact()
    sentences = _sentences(text)
    all_emails = list(
        dict.fromkeys(
            email
            for sentence in sentences
            if not NOT_ABOUT_THE_JOB.search(sentence.text)
            for email in EMAIL.findall(sentence.text)
            if len(email) <= EMAIL_MAX_CHARS and not NEVER_EMAILS.match(email.split("@")[0])
        )
    )[:20]
    best = Contact()
    cues = [index for index, sentence in enumerate(sentences) if _is_cue(sentence.text)]
    for start in cues[:40]:
        contact = _read_passage(sentences, start, company, all_emails)
        if contact.name and (contact.email or contact.phone or contact.other):
            return best.completed_by(contact) if same_person(best.name, contact.name) else contact
        # Keep looking for a passage that names someone, or says more.
        if contact.name and not best.name:
            best = contact.completed_by(best)
        elif not best:
            best = contact
    return best


def structured_contact(point):
    """The contact a JobPosting's `applicationContact` states."""
    if not isinstance(point, dict):
        return Contact()

    def value(key, limit):
        raw = point.get(key)
        raw = " ".join(raw.split()) if isinstance(raw, str) else ""
        return raw if len(raw) <= limit else ""

    name = value("name", NAME_MAX_CHARS)
    # "HR Department" or "Recruitment Team" is not a contact person.
    if not (NAME.fullmatch(name) and all(_is_name_word(word) for word in name.split())):
        name = ""
    email = value("email", EMAIL_MAX_CHARS).removeprefix("mailto:")
    if not EMAIL.fullmatch(email) or NEVER_EMAILS.match(email.split("@")[0]):
        email = ""
    phone = value("telephone", PHONE_MAX_CHARS)
    if not 8 <= len(re.sub(r"\D", "", phone)) <= 15:
        phone = ""
    url = value("url", OTHER_MAX_CHARS)
    other = url if LINKEDIN_PROFILE.match(url) or BOOKING_LINK.match(url) else ""
    return Contact(name, email, phone, other)
