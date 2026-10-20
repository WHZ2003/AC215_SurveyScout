"""Concepts: the nodes of the library's graph index, extracted the same way from papers and queries.

The data-processor extracts concepts from every chunk and links the papers that share them; the
mcp-service extracts concepts from each query and looks them up in the same graph. Like the
embedding model (embeddings.py), the extractor is defined once, so both sides agree on what a
concept looks like: lower case, singular, one to four words, with hyphens read as spaces so that
'long-context' and 'long context' meet, such as 'retrieval augmented generation' or 'kv cache'.

The heuristic needs no model. It cuts the text at punctuation and stopwords, the way RAKE does,
and keeps every phrase of two to four words that neither starts nor ends with a filler word. A
single word is a concept only when it is written as an acronym or a name ('RAG', 'LLMs', 'LoRA'):
plain single words ('designed', 'sample') were most of the noise on real abstracts. The graph then
links papers only through concepts a few papers share, and only on enough evidence (is_specific).

The openai extractor in processor/graph.py writes cleaner concepts, single words included, and
passes them through normalize_concept. Queries (query_concepts) keep every single content word,
because the graph only matches the concepts it holds.
"""

import re
from collections.abc import Iterable

VERSION = "3"  # change it whenever extraction changes, so the pipeline extracts again
MAX_WORDS = 4
MAX_LENGTH = 80

_SEGMENT = re.compile(r"[.,;:!?()\[\]{}\"'/|]+|\s-\s|\n|state[\s-]+of[\s-]+the[\s-]+art", re.I)
_TOKEN = re.compile(r"[A-Za-z0-9]+")

# Words that end a phrase: function words and the verbs abstracts are written with
_STOPWORDS = frozenset(
    """
    a about above across after against all also am among an and another any are as at be
    because been before being below between both but by can could did do does doing done during
    each either et etc even every few for from had has have having he her here hers his how i if
    in into is it its itself just less least may might more most much must my neither no nor not
    of off on once only onto or other our ours out over own per she should so some such than that
    the their them then there these they this those through thus to too under until up upon us
    very via was we were what when where whereas whether which while who whom whose why will with
    within without would yet you your however therefore hence moreover furthermore additionally
    finally specifically particularly respectively often usually typically largely highly mainly
    well one two three four five behind beyond toward towards around along despite since unlike
    like including include includes included given due rather instead able unable whereby many
    propose proposes proposed present presents presented introduce introduces introduced show
    shows showed shown demonstrate demonstrates demonstrated use uses used using based achieve
    achieves achieved provide provides provided find finds found enable enables enabled enabling
    allow allows allowed make makes made making require requires required remain remains improve
    improves improved improving outperform outperforms outperformed evaluate evaluates evaluated
    develop develops developed investigate investigates investigated explore explores explored
    consider considers considered leverage leverages leveraging apply applies applied compare
    compares compared perform performs performed obtain obtains obtained yield yields lead leads
    led call called named known aim aims aimed focus focuses focused address addresses addressed
    reveal reveals revealed suggest suggests suggested study studies studied incorporate
    incorporates incorporated extend extends extended designed offer offers offered rely relies
    relying identify identifies identified reduce reduces reduced increase increases increased
    possess possesses comprise comprises comprising contain contains containing exhibit exhibits
    exhibited ensure ensures ensuring capture captures captured produce produces produced employ
    employs employed utilize utilizes utilized utilizing adopt adopts adopted conduct conducts
    conducted release released available
    """.split()  # noqa: SIM905 - a word list reads better as text than as a list literal
)

# Words ending in -ly that are nouns, not adverbs; every other -ly word ends a phrase
_NOT_ADVERBS = frozenset({"anomaly", "assembly", "family", "italy", "monopoly", "reply", "supply"})

# Words that may sit inside a concept but never start or end one ('a novel retrieval framework')
_WEAK = frozenset(
    """
    novel new various different existing recent several multiple significant significantly
    extensive comprehensive effective specific key main further overall current previous prior
    simple strong good better best competitive promising superior crucial important substantial
    remarkable notable wide broad diverse relevant external internal trained tuned larger smaller
    higher lower pre large real high additional future
    """.split()  # noqa: SIM905
)

# Words too broad to be a concept on their own, or in a phrase of nothing else ('learning model');
# beside a specific word they still count ('time series', 'kv cache')
_GENERIC = frozenset(
    """
    model method approach framework task result performance paper work study system data dataset
    benchmark problem technique experiment evaluation analysis algorithm training learning
    language information knowledge feature quality accuracy improvement application domain
    process set number way case type level time research field area challenge issue limitation
    capability ability effectiveness efficiency efficient baseline setting scenario impact role
    art state need step stage part form order term point example aspect world sota f1
    generation input output text tool user human question answer score metric github
    """.split()  # noqa: SIM905
)

_KEEP_S = ("ss", "us", "is", "as", "ics", "ous")
_DROP_ES = ("ches", "shes", "xes", "sses")
_IRREGULAR = {
    "analyses": "analysis",
    "biases": "bias",
    "caches": "cache",
    "hypotheses": "hypothesis",
    "indices": "index",
    "matrices": "matrix",
    "series": "series",
    "species": "species",
    "vertices": "vertex",
}


def _singular(word: str) -> str:
    """A crude singular, enough to join 'language models' with 'language model'."""
    if word in _IRREGULAR:
        return _IRREGULAR[word]
    if len(word) <= 3:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(_DROP_ES):
        return word[:-2]
    if word.endswith(_KEEP_S) or not word.endswith("s"):
        return word
    return word[:-1]


def _is_word(token: str) -> bool:
    """A token that can be part of a concept: it has a letter, and is no stopword or adverb."""
    if token in _STOPWORDS or not any(ch.isalpha() for ch in token):
        return False
    return not (token.endswith("ly") and len(token) > 4 and token not in _NOT_ADVERBS)


def _is_name(raw: str) -> bool:
    """'RAG', 'LLMs', 'LoRA': a capital after the first letter, so not just a sentence start."""
    return any(ch.isupper() for ch in raw[1:])


def _runs(text: str) -> list[list[tuple[str, bool]]]:
    """Maximal runs of content words, in order: each word singular, and whether it is a name."""
    runs: list[list[tuple[str, bool]]] = []
    for segment in _SEGMENT.split(text):
        current: list[tuple[str, bool]] = []
        for raw in _TOKEN.findall(segment):
            token = raw.lower()
            if _is_word(token):
                current.append((_singular(token), _is_name(raw)))
            elif current:
                runs.append(current)
                current = []
        if current:
            runs.append(current)
    return runs


def _acceptable(words: list[str], single_word: bool) -> bool:
    """Whether a phrase can be a concept: no filler at its ends, not only broad words.

    `single_word` says whether a one-word phrase may be a concept at all.
    """
    if words[0] in _WEAK or words[-1] in _WEAK or len(" ".join(words)) > MAX_LENGTH:
        return False
    if all(word in _GENERIC for word in words):
        return False
    if len(words) > 1:
        return True
    word = words[0]
    return single_word and len(word) >= 3 and sum(ch.isalpha() for ch in word) >= 2


def _extract(text: str, every_word: bool) -> list[str]:
    """Candidate concepts once each, in order; one-word ones are names unless every_word."""
    found: dict[str, None] = {}
    for run in _runs(text):
        for size in range(1, MAX_WORDS + 1):
            for start in range(len(run) - size + 1):
                window = run[start : start + size]
                words = [word for word, _ in window]
                single_word = every_word or window[0][1]
                if _acceptable(words, single_word):
                    found.setdefault(" ".join(words), None)
    return list(found)


def extract_concepts(text: str) -> list[str]:
    """Every candidate concept of a document: phrases, and single words written as names."""
    return _extract(text, every_word=False)


def query_concepts(text: str) -> list[str]:
    """Every candidate concept of a query; single content words too, since a model may have
    indexed them and the graph only matches the concepts it holds."""
    return _extract(text, every_word=True)


def normalize_concept(phrase: str) -> str | None:
    """A concept written by a model, in the heuristic's form; None when it is not a concept."""
    words = [_singular(token) for token in _TOKEN.findall(phrase.lower())]
    if not words or len(words) > MAX_WORDS or not all(_is_word(w) for w in words):
        return None
    return " ".join(words) if _acceptable(words, single_word=True) else None


def is_specific(shared: Iterable[str]) -> bool:
    """Whether shared concepts are enough evidence that two texts are about the same thing.

    One shared word ('window') is often chance; a shared phrase ('kv cache') or two shared
    concepts rarely are. The graph links papers, and graph_search matches queries, on this.
    """
    names = list(shared)
    return len(names) >= 2 or any(" " in name for name in names)
