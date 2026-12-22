"""Facet-record form of the Part 1 prompts (2026-12-21), kept for term_types.py, is_a.py and the baselines.

In this form Task A returns facets, each with its parent type and the types that answer it, and
Task B is asked once per facet which type its types are kinds of. Since 2026-12-21 (late) the
tasks are separated: Task A writes types only and Task B establishes every is-a edge; those
prompts are in prompts.py, which re-exports the names below for the older runners.

Each task is a pair (INSTRUCTIONS, PROMPT). INSTRUCTIONS go in the system prompt
*before* the cached corpus and must stay stable (any edit invalidates the cache for
every task). PROMPT is the per-task user message and can change freely.

Wording since 2026-12-21 (the user's decision: "values become types"). A TYPE is a class of
things, what runs up to that day called a value: "e-money token", "proof-of-stake system". A
FACET is a question that divides one type, its parent type, into narrower types; it is what
those runs called a type (and run v1 a term type). Is-a holds between types only and means
subsumption, so the result fits the definition the instructions give: a TAXONOMY is an ontology
without non-taxonomic relations or axioms, with types as nodes and is-a as the only relation. A
facet labels the group of sibling types that one question separates. Task A writes facets with
their types and names the parent type of each facet; Task B decides, once per facet, of which
type its types are kinds. The model's answer uses the keys "facets", "types", "type" and
"parent_type". The stored files keep the earlier names, because every reader of the results
uses them: term_types.json holds the facets under "term_types", the types of a facet under
"values" (the type's name under "value") and the parent type under "asked_of" as well
(term_types.legacy_shape). The prompts that produced run v1 are frozen in prompts_v1.py and
are exported from here when TAXONOMY_RUN=v1 (end of file).

The notes below predate that change and keep the words of their day: "type" in them means
facet and "value" means type; "asked_of" is the field now called "parent_type".

Design notes (rewrite of 2026-12-20, not yet run against a model). Each change answers a
weakness measured in run v1 (paper, Section 5):
- Purpose stated. The instructions say that types become tagging labels for short Web texts
  and facet questions for search. v1 gave the model no use for its output, and the catalogue
  did not raise tagging F1 over a flat label list.
- Values as membership tests, neutral labels, no absence-only values. In v1, 30 of 317 value
  labels carried a jurisdiction or source tag, 31 were negations or residual classes, and
  definitions restated labels.
- No yes/no type for a single category; one question per type. 27 of 93 v1 types had two
  values and 18 questions were compound.
- Technical dimensions asked for explicitly. v1 missed 13 of the 39 dimensions of the two
  academic taxonomies and had no layer dimension (RQ7 failure case); tagged content used
  the technology half of the DAG most.
- Inventory before records (Task A). Thinking is off for the Task A call, so the answer
  itself holds a first pass over the documents before the records are written.
- Output budget (Task A). v1 spent 85.7K output tokens on 93 types, so every field has a word
  limit. Since 2026-12-21 the prompt sets no limit on the number of types (the user's
  decision): the DeepSeek path of the runner allows up to 384K output tokens, while on a Claude
  model the answer can end at the 128K ceiling, where the runner keeps the complete records.
- Tests for is-a, direct parent, "none" as a correct answer (Task B). v1 weights were flat
  (two parents at 0.32 each), node pairs were proposed as each other's parent, depth reached
  14, and "none" received a median 0.13.
- Citation that ties parent to child, quotes of 6 to 30 words. In v1 Task B some top entries
  cited nothing and rejected quotes were short phrases from long sections.

Facet expansion (refinement of 2026-12-21, not yet run against a model). Task A discovers
the types of each category from the corpus and Task B expands a type into child types by
is-a, so a Task A record now carries what that expansion needs:
- "asked_of" (Task A, new field after "question"). Every type states which things its facet
  question is asked of: a whole class of things (an entry type) or the things that took a
  named value of a broader type (a follow-up type). v1 left this implicit, so Task B had to
  guess the scope of each question; its weights were flat and node pairs were proposed as
  each other's parent.
- Expansion pass (Task A). After the entry types of a category, each value is checked for a
  further criterion in the corpus, which is written as a follow-up type. In v1 nodes collapsed
  on one value (96% of the items at the DLT data structure were "blockchain") and the
  catalogue had no layer dimension (RQ7 failure case).
- One category per type, by the kind of thing the question sorts (Task A). Task B looks for
  a parent inside the child's category only, so a follow-up type filed under another category
  than the type it follows can never be attached.
- asked_of read first, under_values kept (Task B). The tests are stated in terms of what a
  question is asked of. Both variants return the values of the parent under which the child
  is asked, and is_a.py keeps them on the entry and on the edge of taxonomy_dag.json, so a
  facet walk can go from a chosen value to the child questions.
A catalogue without "asked_of" (run v1, the baselines saved before this change) still works:
is_a.py adds the field to the Task B prompt only where a record has it.
"""
from taxonomy.settings import RUN

# Shared system instructions: who the model is, what the taxonomy is for, what a type, a facet
# and a taxonomy are, grounding rules, quality rules. The three headings "Definitions used in
# this work:", "Grounding rules (strict):" and "Quality rules:" and the numbering (grounding 1-3,
# quality from 4, single digits) are relied on by taxonomy/baselines/ablate.py.
TAXONOMIST_INSTRUCTIONS = """\
You are an expert taxonomist of crypto-asset and distributed-ledger (DLT) terminology, \
working across law, financial regulation and computer science.

You are given a corpus (<context_corpus>) of documents. Each <document> has an integer \
index and metadata (document type, jurisdiction, title, year) and is split into \
<section label="..."> blocks. A legal instrument opens with its definitional sections \
(definitions, glossaries, classification criteria) and continues with sections that apply \
them (recitals, scope, requirements per class of asset, actor or activity). A classification \
criterion can appear in either part: as a defined term, or as a threshold, exemption or \
condition in an operative provision. The corpus is your only source of truth: use outside \
knowledge only to recognise what the corpus says, never to add content it does not contain.

How the result is used. The result is a taxonomy: types of things and the is-a relation \
between them, under five root types (crypto-asset, DLT system, actor, activity, obligation \
or risk). It becomes the label space for Web content about DLT and crypto-assets: short \
texts such as the title and abstract of a paper or patent, or the description of a token, \
are tagged with the types they are about, each tag backed by a phrase of the text, and a \
text tagged with a type counts under every type above it. It also drives search by facets: \
a facet question is put to a user about the things of one type, the types that answer it \
are the options, and the chosen type opens its own facets, whose questions are asked next. \
A type therefore helps only if a short description of a concrete asset, system, actor or \
activity can show that the thing belongs to it, and a facet helps only if its question can \
be answered for such a thing.

Definitions used in this work:
- A TYPE is a class of things: a kind of crypto-asset, DLT system, actor, activity, or \
obligation or risk that the corpus defines or sets apart, e.g. "e-money token", \
"permissioned ledger", "custodial wallet provider", "proof-of-stake system". A type has a \
membership test: the property that puts a thing in it.
- A TERM is a word or phrase by which a source names a type, e.g. "crypto-asset", \
"stablecoin", "VASP". Sources may use different terms for one type, and one term for \
different types.
- X IS-A Y between two types means that every thing of type X is also a thing of type Y: X \
is a kind of Y. The five ROOT TYPES are "crypto-asset" (also named digital asset, virtual \
asset or token), "DLT system", "actor", "activity" and "obligation or risk"; every other \
type is a kind of one of them.
- A FACET is a question that divides one type, its PARENT TYPE, into narrower types. The \
question is asked of a thing of the parent type, and each type listed under the facet is \
one answer and is-a the parent type. E.g. the facet "consensus mechanism" asks of a DLT \
system how its transactions are validated and divides it into proof-of-work system, \
proof-of-stake system and others; a facet on how validators are selected has the parent \
type proof-of-stake system. An ENTRY FACET has a root type as its parent type. A facet is \
not a type: it is the criterion by which a type is divided, and is-a holds between types only.
- A facet is GROUNDED when at least one passage in the corpus explicitly uses its question \
as a criterion, or defines several types that differ along it. A type is grounded when a \
passage defines it or sets it apart from other things.
- A TAXONOMY is an ontology without non-taxonomic relations or axioms: it holds only types \
and the is-a relation between them. Relations of any other kind between types (for example \
part-of, issued-by or regulated-by) and logical constraints on them are outside it. This \
work builds a taxonomy: the types are its nodes, is-a is the only relation between them, \
and a facet only labels the group of types that one question separates.

Grounding rules (strict):
1. Every facet and every type carries at least one citation of the form \
{"doc": <document index, integer>, "section": "<section label copied exactly>", \
"quote": "<verbatim passage from that section, 6 to 30 words>"}. One citation per type is \
enough; a facet that recurs across sources cites up to three different documents.
2. The quote is one continuous passage copied verbatim from the cited section (line breaks \
and hyphenation may be ignored): no paraphrase, no ellipsis, no joining of separate \
passages, and long enough to be found again in a long section. Never cite a section that \
does not exist.
3. If a candidate facet or type cannot be grounded, omit it.

Quality rules:
4. One question per facet. Do not merge two distinct questions into one facet, and do not \
split one question into two because two sources name it differently. When sources use \
different names for the same question, keep one facet and list the other names in \
"aliases". Do not open a facet for a single class that fits as a type under an existing facet.
5. A type is a class of things, not the vocabulary of one source. When several sources \
name the same class differently, keep one type under a neutral name and give the source \
terms in its definition. Put a jurisdiction in a name only when the class exists in that \
jurisdiction alone. Where jurisdictions or sources disagree on the types or thresholds of a \
facet, keep the facet once and record the disagreement in "notes", citing each side.
6. Name each type as a kind of thing: a noun phrase that completes "this is a ...", such \
as "e-money token" or "proof-of-work system", not the bare answer to the question ("one \
official currency", "proof of work"), and unique in the catalogue. Each definition is a \
membership test: the observable property that puts a thing in this type and separates it \
from the other types of the facet. It does not restate the name and does not describe a \
legal consequence. Keep the types of a facet at one level of generality and as mutually \
exclusive as the sources allow. Avoid a type defined only by absence ("not X", "other", \
"none") unless a source defines that class in those terms, because a text can rarely show \
an absence; a facet may then hold a single type. When the corpus divides one type further, \
the narrower types belong to a facet whose parent type is that type, not to this facet.
7. Word each question as a facet question: one question about one thing of the parent \
type, without "and" or "or" joining two questions, with that thing as its subject, \
answered by picking among the types. Facet names are short noun phrases without \
parentheses. In "parent_type", write the name of the type the facet divides exactly as it \
is written where that type is listed, or the root type for an entry facet.
8. Prefer facets that recur across sources or that a source relies on to draw a legal, \
prudential or technical boundary, but give coverage priority: an unusual, clearly grounded \
facet from a single source is still wanted. Facets of the technology itself count as much \
as legal ones: the academic taxonomies in the corpus set out their dimensions explicitly, \
and each of those is wanted as a facet with its types.
9. Output valid JSON only: no prose before or after it, no markdown code fences, no comments.
"""

# Task A: discover the types of the corpus (the nodes of the taxonomy) and the facets that
# divide them, entry facets first and then the facets below each type.
# "Read the whole corpus. ", "Return a single JSON object" and " Keep quotes short and verbatim."
# are replaced or removed by taxonomy/baselines (zeroshot.py, ablate.py): keep each verbatim and
# only once. ablate.py also drops every line that contains the word "citations" in quotes.
# The answer uses the keys "facets", "types", "type" and "parent_type"; term_types.legacy_shape
# stores them as "term_types", "values", "value" and "asked_of", the names every reader of
# term_types.json uses.
TASK_A_PROMPT = """\
Task A: discover the types that the corpus defines or sets apart, and the facets that \
divide them. The types are the nodes of the taxonomy; Task B settles the is-a edges afterwards.

Read the whole corpus. Produce every grounded facet, with its types, that the corpus uses, \
explicitly or implicitly, to classify (a) crypto-assets, digital assets and tokens, (b) DLT \
systems, networks and protocols, (c) actors, service providers and intermediaries, (d) \
activities, services and transactions, and (e) obligations, risks and regulatory treatments \
when they are themselves used as classification criteria.

Each facet belongs to exactly one of these five categories, given in "applies_to": the \
category of the root type that its types are kinds of. A facet that divides assets, DLT \
systems (technology), actors or activities has that category even when its types are legal \
classes. Use obligation_or_risk for a facet whose types are obligations, risks or \
regulatory treatments themselves, such as the kinds of risk an activity poses or the tiers \
of a requirement. A facet has the category of its parent type; Task B looks for the parent \
type of a facet only inside its category.

Find the types at every level the corpus supports. In each category start with the entry \
facets, which divide the root type (crypto-asset, DLT system, actor, activity, obligation \
or risk). Then expand: for each type you have written, check whether the corpus tells the \
things of that type apart by a further criterion, such as a sub-class, a threshold, an \
exemption or a design choice. If it does, write a facet whose "parent_type" is that type \
and list the narrower types under it. Expand those types in the same way, as deep as the \
corpus goes. A type that most things of a category belong to is where a further facet is \
needed most, because nothing below it tells those things apart. A facet and its types have \
to be grounded like any other: do not invent one to fill a level. When the things a \
question is asked of are not yet a type in your list, write that type first if the corpus \
grounds it; otherwise describe them in "parent_type" in the words of the corpus.

Do not let one umbrella facet absorb a category. A facet that asks which kind of asset, \
actor, service or obligation a thing is lists whole classes as its types and is one entry \
facet, no more. The corpus tells those classes apart, and divides each of them, by further \
criteria: the sub-classes that one instrument names under a class, a role in a process, a \
status reached by crossing a threshold, a form of authorisation or registration, a property \
of the design. Each such criterion is a facet of its own, usually with one of the \
umbrella's types as its parent type. Every candidate of the inventory ends in one of three \
places: as a facet, as a type under a facet that asks exactly that question, or in \
"coverage_notes" with the reason it was left out. A candidate is not dropped because a \
broader facet touches its topic.

Work in two steps inside one answer. First fill "inventory": for each of the five categories, \
the working names of every candidate facet you noticed, each followed by the indexes of \
the documents that use it. Place a candidate after the candidate that lists its parent type \
and mark it with that type, as in the schema. Go through the documents one by one for this, \
including the operative sections of the legal instruments and every dimension the academic \
taxonomies list. Then merge the candidates that ask the same question and write one record \
under "facets" for each remaining one that is grounded.

Return a single JSON object with exactly this schema, keys in this order:

{
  "inventory": {
    "asset": ["working name (docs 2, 4, 13)", "working name, under <parent type> (docs 4)"],
    "technology": [],
    "actor": [],
    "activity": [],
    "obligation_or_risk": []
  },
  "facets": [
    {
      "id": "snake_case_identifier",
      "name": "Name of the facet, at most 5 words",
      "applies_to": "asset | technology | actor | activity | obligation_or_risk",
      "parent_type": "The type this facet divides, at most 8 words. Entry facet: a root type, e.g. 'DLT system'. Otherwise the name of a type listed under another facet, e.g. 'proof-of-stake system'",
      "question": "The facet question, at most 20 words, e.g. 'What does the token reference to maintain a stable value?'",
      "description": "1-2 sentences, at most 40 words, on how the corpus uses this facet to draw a boundary.",
      "aliases": ["other names the sources use for the same facet"],
      "types": [
        {
          "type": "name of the type as a kind of thing, at most 6 words",
          "definition": "membership test, at most 25 words",
          "citations": [{"doc": 4, "section": "exact section label", "quote": "verbatim, 6 to 30 words"}]
        }
      ],
      "citations": [{"doc": 4, "section": "exact section label", "quote": "verbatim, 6 to 30 words"}],
      "sources": {
        "documents": [4, 13],
        "jurisdictions": ["EU", "US"],
        "document_classes": ["legal_instrument", "taxonomy_framework"]
      },
      "notes": "Jurisdictional or source conflicts and boundary cases in at most 40 words, or an empty string."
    }
  ],
  "coverage_notes": "Facets considered but omitted as ungrounded, and sections found to contain no classification criteria."
}

Order facets by applies_to (asset, technology, actor, activity, obligation_or_risk). Within a \
category, write each entry facet and then the facets below its types before the next entry \
facet, and take the entry facets grounded in the most documents first. Aim for \
completeness. There is no limit on the number of facets or types: write every grounded one \
of the inventory, in all five categories, and do not stop while any remains unwritten. Do \
not pad the list either: a facet or a type that is not grounded stays out. Keep every \
field within its word limit. Keep quotes short and verbatim.
"""


def with_manifest(prompt: str, manifest: str) -> str:
    """Append the exact document indexes and section labels so citations can copy them verbatim."""
    return (prompt + "\nDocument indexes and section labels present in the corpus. Copy a section label "
            "exactly as written here (case, punctuation and all); no other labels exist:\n" + manifest)


# Task A as one call per category (term_types.py --by-category). The single call of 2026-12-21 on
# deepseek-v4-pro listed 211 candidates in its inventory and wrote 38 records: every technology
# dimension, but the actor, activity and obligation categories as one umbrella record each. One
# call per category gives each category a whole answer.
TASK_A_CATEGORIES = {
    "asset": "crypto-assets, digital assets and tokens",
    "technology": "DLT systems, networks and protocols",
    "actor": "actors, service providers and intermediaries",
    "activity": "activities, services and transactions",
    "obligation_or_risk": "obligations, risks and regulatory treatments used as classification criteria",
}


def for_category(prompt: str, category: str) -> str:
    """The Task A user message restricted to one category. The paragraph goes at the very end,
    after the manifest: the calls then share the system message and the rest of the user message,
    and all of that is read from the provider's cache from the second call on."""
    return prompt + f"""

This call covers one category only: applies_to "{category}", that is {TASK_A_CATEGORIES[category]}. \
Four other calls over the same corpus cover the other categories, so write nothing for them: fill the \
"inventory" list of this category, leave the other four lists empty, and write facets of this \
category alone. A facet belongs to the category of the root type that its types are kinds of; leave \
a facet whose types are things of another category to that call. Give this one category the whole of \
your attention: go through every document for it, list every candidate, then write every grounded \
one, and expand each type, facet by facet, before you move to the next entry facet. There is no \
limit on the number of records.
"""

# Task B: the is-a edges of the taxonomy. Sibling types share their parent type, so the question
# is put once per facet: which type do the types of this facet divide? The catalogue of facets
# and types is a cached system block (see is_a.catalogue_block); the per-facet question is the
# user prompt.
TASK_B_CATALOGUE_HEADER = """\
<type_catalogue source="Task A output, generated from the corpus above">
The following facets were extracted from the corpus. Each has an id, a category \
(applies_to), its facet question, the parent type it divides (parent_type, where recorded), \
the types listed under it and its aliases. Those types, and the root type of each category, \
are the only nodes available for the is-a hierarchy.
"""
TASK_B_CATALOGUE_FOOTER = "\n</type_catalogue>\n"

# The "none" option of the token-probability variant (one line of {options}).
TASK_B_NONE_OPTION = ("none: no option lists the parent type; the types of X are kinds of the root type of the "
                      "category only (X is an entry facet)")

# The task, the purpose of the hierarchy and the tests for is-a, shared by both variants.
TASK_B_IS_A = """\
Task B: place the types of one facet in the is-a hierarchy of the taxonomy.

How the hierarchy is used. The taxonomy holds types and is-a between them. Content tagged \
with a type counts under every type above it, and a search is narrowed by walking down: the \
facet question of a type is asked, the answer is one of the types under that facet, and \
the facets of that type are asked next. A type hung under a parent that is merely related \
to it puts content and searches in the wrong place.

X is a facet: one question and the types that answer it. Those types share one parent \
type, because the question is asked of the things of that type, and the task is to find \
it. "A is-a P" between two types means that every thing of type A is also a thing of type \
P: A is a kind of P. The parent type P of X passes all three tests:
- Subsumption: every thing that belongs to any type of X also belongs to P.
- Division: X's question is asked of the things of type P, and X's types divide them.
- Directness: no other type lies between. If X's types are kinds of P and P is a kind of \
Q, the parent type is P, and Q gets little or no weight.

Each option is another facet of the same category and stands for the types listed under \
it. Choose the option that lists the parent type of X, and name that type. Where a facet \
has "parent_type", it records the type that Task A took its question to be asked of; start \
there. If X's parent_type names a type listed under an option, test that option first. If \
it names a root type, X is an entry facet and "none" is the likely answer. Task A wrote \
parent_type from the same corpus and it can be wrong or missing, so check it against the \
types of the option and against the corpus before relying on it.

Is-a is the only relation of the taxonomy, and it is directional and not reflexive: two \
types that are related in another way are not in an is-a relation. That covers a part and \
its whole, a thing and its attribute, a cause and its consequence, a rule and the class it \
applies to, and two types that merely concern the same topic or come from the same source. \
Two facets that divide the same type in different ways are siblings: neither lists the \
parent type of the other.

X has two parent types only when its types are kinds of both, independently of each other.

"none" means no option lists the parent type: the types of X are kinds of the root type of \
the category and of nothing narrower. It is a correct answer whenever that is the case; do \
not settle for the closest topic.
"""

# Verbalised variant (Claude, which returns no log probabilities): the model writes the
# distribution. In each entry the parent types and the rationale come before the number, so
# the tests are applied before a probability is written. normalise() reads the keys by name
# and keeps "parent_types" on the entry; export_dag() copies it to the edge.
TASK_B_PROMPT = TASK_B_IS_A + """
FACET (X):
{child}

CANDIDATES (Y), the other facets of X's category; use their ids exactly. Each line gives \
the id, the name, the facet question and, in brackets where recorded, the parent type. The \
types listed under each candidate are in the type catalogue above:
{candidates}

Decide how probable it is, for each candidate, that the parent type of X is one of its \
types, using the corpus as the only evidence of how the sources relate these types. Return \
a single JSON object, with the keys of each entry in this order:

{{
  "child": "{child_id}",
  "distribution": [
    {{"parent": "<candidate id or none>",
     "parent_types": ["the types of this candidate that X's types are kinds of, named as in the catalogue; empty for none or when no type fits"],
     "rationale": "at most 30 words on which tests pass or fail for this candidate",
     "probability": 0.0,
     "citations": [{{"doc": 4, "section": "exact section label", "quote": "verbatim, 6 to 30 words"}}]}}
  ]
}}

Rules: probabilities are non-negative and sum to 1 across the distribution; give weight only \
to candidates that list a type passing the tests, and give "none" the weight of the case \
that no candidate does; a candidate for which you can name no type in "parent_types" fails \
the tests and gets little or no weight; include "none" as an entry (it may have probability \
0); list at most {k} entries and omit candidates whose probability would be below 0.01; \
order by probability, highest first. The top entry, unless it is "none", must cite at least \
one passage in which a source defines a type of X as a kind of the parent type, or divides \
the parent type by X's question; citations may be empty for "none" or for low-probability \
entries. Output valid JSON only.
"""

# Task B, token-probability variant (DeepSeek, which returns log probabilities). The model does
# not write probabilities: it writes one option label as the value of "choice", before any
# rationale, and the runner reads the probability of every option from the token distribution
# at that label (taxonomy.establishment.is_a.choice_probs). Labels are single characters (A-Z,
# then a-z, then 0-9 for very large categories), so each option is one token. The tests
# therefore have to be stated before the answer: nothing written after "choice" can change it.
TASK_B_LOGPROB_PROMPT = TASK_B_IS_A + """
FACET (X):
{child}

OPTIONS: the other facets of X's category, and "none". Each option has a one-character \
label; labels are case-sensitive. A line gives the id, the name, the facet question and, in \
brackets where recorded, the parent type. The types listed under each option are in the \
type catalogue above:
{options}

Using the corpus as the only evidence of how the sources relate these types, apply the \
three tests and choose the option that lists the parent type of X, or "none" when no option \
does. Return a single JSON object:

{{
  "choice": "<label>",
  "support": [
    {{"option": "<label>",
     "parent_types": ["the types of this option that X's types are kinds of, named as in the catalogue; empty for none or when no type fits"],
     "rationale": "at most 30 words on which tests pass or fail for this option",
     "citations": [{{"doc": 4, "section": "exact section label", "quote": "verbatim, 6 to 30 words"}}]}}
  ]
}}

Rules: "choice" is the first key and holds exactly one label from OPTIONS; write it before any \
rationale and do not state probabilities. "support" lists at most {k} options: the chosen one \
first, then any other options that list a type passing the tests or coming close. In \
rationales, name options by their id, never by their label. The chosen option, unless it is \
none, must name in "parent_types" at least one of its types and cite at least one passage in \
which a source defines a type of X as a kind of that type, or divides that type by X's \
question; citations may be empty for none or for weak options. Output valid JSON only.
"""

TASKS = {
    "A": (TAXONOMIST_INSTRUCTIONS, TASK_A_PROMPT),
    "B": (TAXONOMIST_INSTRUCTIONS, TASK_B_PROMPT),
    "B-logprob": (TAXONOMIST_INSTRUCTIONS, TASK_B_LOGPROB_PROMPT),
}

# Run v1 keeps the prompts it was produced with; every later run uses the prompts above.
if RUN == "v1":
    from taxonomy.establishment.prompts_v1 import (  # noqa: E402,F401,F811
        TASK_A_PROMPT, TASK_B_CATALOGUE_FOOTER, TASK_B_CATALOGUE_HEADER, TASK_B_LOGPROB_PROMPT,
        TASK_B_NONE_OPTION, TASK_B_PROMPT, TASKS, TAXONOMIST_INSTRUCTIONS, with_manifest)
