"""Prompts for taxonomy generation: Task A writes the types (the nodes), Task B the is-a edges.

Separation of the two tasks (the user's decision of 2026-12-21: "Task B should be edge
establishment. Lets separate Task A and Task B. Task A should generate the root types as well.
Dont limit the root types to five"):

- Task A (type_nodes.py) finds the types of the corpus and nothing else. It does not say which
  type is a kind of which. It also finds the root types, the most general classes; their number
  is open. A type carries its name, a definition that states its nearest broader class in plain
  words and the property that sets it apart, the terms the sources use for it, its facet
  questions (the questions by which the corpus divides it into narrower types) and citations.
  The corpus is too large for one answer to hold every type, so the task runs in two steps over
  one cached context: step 1 returns the root types and an inventory of candidate types under
  each, step 2 is asked once per root type and returns the records of its types.
- Task B (type_edges.py) weighs the is-a edges. Its context is the corpus and the output of
  Task A, and its questions follow the taxonomy of that output (the user's decisions of
  2026-12-21): a type sits under the broader class its definition names, else under its root
  type. An edge is the statement "One kind of 'Y' is 'X'" (the user's wording of 2026-12-22:
  the child type stands last, so that its likelihood is that of the next token after "One kind
  of 'Y' is"). One parent type Y at a time, from each root type down, the types X directly
  under Y are listed under one-character labels. The weight of an edge is read from the tokens
  of the answer (DeepSeek returns log probabilities) and averaged over several orders of the
  list. In the default form the answer is made to start with the sentence "One kind of 'Y' is
  [" and the weight is the probability of the label of X as the next token, so the weights of
  the types under one parent sum to 1. In the other form every statement is marked true or
  false and the weight is the probability of `true`. The model never states a probability.

A TYPE is a class of things, a FACET QUESTION a question by which a type is divided, and a
TAXONOMY an ontology without non-taxonomic relations or axioms: types are its nodes and is-a,
meaning subsumption, is its only relation.

The prompts of the earlier forms are kept for the runners and baselines that use them:
prompts_facets.py (facet records with a parent type; term_types.py, is_a.py), re-exported here,
and prompts_v1.py (run v1). None of the prompts below has been run before 2026-12-21.
"""
from taxonomy.establishment.prompts_facets import *  # noqa: F401,F403  (TASKS, TASK_A_PROMPT, with_manifest, ...)

# ------------------------------------------------------------------------------------------
# Task A: types. System instructions, placed before the cached corpus: keep them stable, any
# edit invalidates the cache of every call.
# ------------------------------------------------------------------------------------------
TYPE_INSTRUCTIONS = """\
You are an expert taxonomist of crypto-asset and distributed-ledger (DLT) terminology, \
working across law, financial regulation and computer science.

You are given a corpus (<context_corpus>) of documents. Each <document> has an integer \
index and metadata (document type, jurisdiction, title, year) and is split into \
<section label="..."> blocks. A legal instrument opens with its definitional sections \
(definitions, glossaries, classification criteria) and continues with sections that apply \
them (recitals, scope, requirements per class of asset, actor or activity). A class of \
things can be set apart in either part: by a defined term, or by a threshold, exemption or \
condition in an operative provision. The corpus is your only source of truth: use outside \
knowledge only to recognise what the corpus says, never to add content it does not contain.

How the result is used. The result is a taxonomy: types of things and the is-a relation \
between them. It is built in two tasks. Task A, yours, finds the types, which are the \
nodes. Task B comes afterwards and establishes the is-a edges; it does not see the corpus, \
only what you write about each type, so every type has to be described well enough to be \
placed among the others. The taxonomy becomes the label space for Web content about DLT \
and crypto-assets: short texts such as the title and abstract of a paper or patent, or the \
description of a token, are tagged with the types they are about, each tag backed by a \
phrase of the text, and a text tagged with a type counts under every type above it. It \
also drives search by facets: a facet question of a type is put to a user, the narrower \
types that answer it are the options, and the chosen type opens its own facet questions. \
A type therefore helps only if a short description of a concrete thing can show that the \
thing belongs to it.

Definitions used in this work:
- A TYPE is a class of things that the corpus defines or sets apart, e.g. "e-money token", \
"permissioned ledger", "custodial wallet provider", "proof-of-stake system". A type has a \
membership test: the property that puts a thing in it.
- A TERM is a word or phrase by which a source names a type, e.g. "crypto-asset", \
"stablecoin", "VASP". Sources may use different terms for one type, and one term for \
different types.
- X IS-A Y between two types means that every thing of type X is also a thing of type Y: X \
is a kind of Y.
- A ROOT TYPE is one of the most general classes of things the corpus classifies: a type \
that is not a kind of any broader class the corpus names within this domain. Root types are \
not given in advance and their number is not fixed; they are found in the corpus like \
every other type.
- A FACET QUESTION of a type is a question by which the corpus divides the things of that \
type into narrower types, e.g. for a DLT system "How are its transactions validated?", for \
a stable-value token "What does the token reference to maintain a stable value?". The \
narrower types that answer it are types in their own right. A type that the corpus does \
not divide carries no facet question.
- A type is GROUNDED when a passage of the corpus defines it or sets it apart from other \
things. A facet question is grounded when a passage uses it as a criterion, or defines \
several types that differ along it.
- A TAXONOMY is an ontology without non-taxonomic relations or axioms: it holds only types \
and the is-a relation between them. Relations of any other kind between types (for example \
part-of, issued-by or regulated-by) and logical constraints on them are outside it. A \
facet question only names the criterion by which a type is divided.

Grounding rules (strict):
1. Every type carries at least one citation of the form \
{"doc": <document index, integer>, "section": "<section label copied exactly>", \
"quote": "<verbatim passage from that section, 6 to 30 words>"}. One citation is enough; \
a type that recurs across sources cites up to three different documents.
2. The quote is one continuous passage copied verbatim from the cited section (line breaks \
and hyphenation may be ignored): no paraphrase, no ellipsis, no joining of separate \
passages, and long enough to be found again in a long section. Never cite a section that \
does not exist.
3. If a candidate type cannot be grounded, omit it. Write a facet question only when the \
corpus divides the type by it.

Quality rules:
4. One class per type. Do not merge two classes into one type, and do not split one class \
because two sources name it differently: keep one type under a neutral name and list the \
source terms in "aliases". Put a jurisdiction in a name only when the class exists in that \
jurisdiction alone. Where sources draw the boundary of a class differently, keep the type \
once and record the difference in "notes".
5. Name each type as a kind of thing: a noun phrase that completes "this is a ...", such \
as "e-money token" or "proof-of-work system", not the answer to a question ("one official \
currency", "proof of work"), and unique among all types.
6. Each definition is a membership test in two parts: the nearest broader class, in plain \
words, and the observable property that sets this type apart within it ("a stable-value \
token that references exactly one official currency"). It does not restate the name and \
does not describe a legal consequence. Avoid a type defined only by absence ("not X", \
"other", "none") unless a source defines that class in those terms, because a text can \
rarely show an absence.
7. Write types at every level of generality the corpus supports: a general class, the \
classes it is divided into, the classes those are divided into, down to the most specific \
class a source defines. A type that most things of its kind belong to needs its narrower \
types most, because nothing below it tells those things apart.
8. Do not record which type is a kind of which, and do not nest records: Task B establishes \
every is-a edge. Say what a type is through its definition and its facet questions only.
9. Word each facet question as one question about one thing of the type, without "and" or \
"or" joining two questions, answerable by naming a narrower type.
10. Give coverage priority: an unusual, clearly grounded type from a single source is \
wanted as much as one that recurs. Classes of the technology count as much as legal ones: \
the academic taxonomies in the corpus set out their dimensions explicitly, and each \
dimension is wanted as a facet question of the type it divides, with its classes as types.
11. Output valid JSON only: no prose before or after it, no markdown code fences, no comments.
"""

# Task A, step 1: the root types and an inventory of the types under each. One call.
TASK_A_ROOTS_PROMPT = """\
Task A, step 1: find the root types and take an inventory of the types under each.

Read the whole corpus. A root type is one of the most general classes of things that the \
corpus classifies in the domain of DLT and crypto-assets: a class that is not a kind of \
any broader class the corpus names within this domain. The corpus classifies, among other \
things, assets and tokens, DLT systems and their components, actors and service providers, \
activities, services and transactions, and obligations, risks and regulatory treatments. \
These are areas to look in, not a list of root types: decide the root types from the \
corpus. There is no fixed number of them, one area may hold several, and a class outside \
these areas is a root type too if the corpus classifies things under it. Two classes are \
separate root types when neither is a kind of the other and no grounded type covers both. \
Do not make a root type of a class that is a kind of another type you list.

For each root type write its record and, under "inventory", the working names of every \
narrower type you noticed that is a kind of it, at every level of generality: the classes \
it is divided into, their sub-classes, and so on down to the most specific class a source \
defines. Follow each name by the indexes of the documents that define or use it. Go \
through the documents one by one for this, including the operative sections of the legal \
instruments and every dimension and class the academic taxonomies list. Put each candidate \
under exactly one root type, the one whose things it is a kind of. The inventory is the \
working list from which step 2 writes the type records, one call per root type, so \
completeness matters more than polish here: list a candidate when in doubt.

Return a single JSON object with exactly this schema, keys in this order:

{
  "root_types": [
    {
      "id": "snake_case_identifier",
      "name": "name of the root type as a kind of thing, at most 6 words",
      "definition": "membership test, at most 30 words",
      "aliases": ["terms by which the sources name this type"],
      "facets": ["facet question by which the corpus divides this type, at most 20 words"],
      "citations": [{"doc": 4, "section": "exact section label", "quote": "verbatim, 6 to 30 words"}],
      "sources": {"documents": [4, 13], "jurisdictions": ["EU", "US"]},
      "notes": "Source conflicts and boundary cases in at most 30 words, or an empty string.",
      "inventory": ["working name of a narrower type (docs 2, 4, 13)"]
    }
  ],
  "coverage_notes": "Classes considered as root types and rejected, with the reason, and sections found to contain no classification."
}

Order the root types by the number of documents that ground them, most first. There is no \
limit on the number of root types or of inventory entries. Keep quotes short and verbatim.
"""

# Task A, step 2: the type records of one root type. One call per root type; {roots} lists every
# root type so the call knows what belongs elsewhere, {inventory} is the root's list from step 1.
TASK_A_TYPES_PROMPT = """\
Task A, step 2: write the types that are kinds of one root type.

ROOT TYPES found in step 1 (id: name. definition):
{roots}

This call covers the root type "{root_id}" ({root_name}) only. Write a record for every \
grounded type that is a kind of it, at every level of generality: the classes it is divided \
into, the classes those are divided into, and so on down to the most specific class a \
source defines. Types that are kinds of another root type are written by other calls over \
the same corpus: leave them out.

INVENTORY of step 1 for this root type (working names, with the documents that use them):
{inventory}

The inventory is a starting list, not a limit. Go through the corpus again for this root \
type, including the operative sections of the legal instruments. Write every candidate \
that is grounded, merge candidates that name the same class, and add the grounded types \
the inventory missed. Every candidate ends in one of three places: as a type, as an alias \
of a type, or in "coverage_notes" with the reason it was left out.

Under "facets" give, for each type, the questions by which the corpus divides it into \
narrower types; those narrower types are among the records you write. Leave the list empty \
for a type the corpus does not divide. Do not say which type answers which question: \
Task B establishes the is-a edges from the names, definitions and facet questions alone.

Return a single JSON object with exactly this schema, keys in this order:

{{
  "root": "{root_id}",
  "types": [
    {{
      "id": "snake_case_identifier, unique",
      "name": "name of the type as a kind of thing, at most 6 words",
      "definition": "membership test, at most 30 words: the nearest broader class in plain words and the property that sets this type apart",
      "aliases": ["terms by which the sources name this type"],
      "facets": ["facet question by which the corpus divides this type, at most 20 words"],
      "citations": [{{"doc": 4, "section": "exact section label", "quote": "verbatim, 6 to 30 words"}}],
      "sources": {{"documents": [4, 13], "jurisdictions": ["EU", "US"]}},
      "notes": "Source conflicts and boundary cases in at most 30 words, or an empty string."
    }}
  ],
  "coverage_notes": "Inventory candidates left out, each with the reason."
}}

Write broader classes before narrower ones, so that the general types are on the page \
first. There is no limit on the number of types: write every grounded one and do not stop \
while any remains unwritten. Do not pad the list either: a type that is not grounded stays \
out. Keep every field within its word limit. Keep quotes short and verbatim.
"""

# Appended to the step-2 prompt when an answer was cut off at the output limit: the call is
# repeated with the ids already written, and writes the rest.
TASK_A_TYPES_CONTINUE = """

An earlier answer for this root type was cut off at the output limit. These types are \
already written (ids):
{done}
Do not write them again. Write the remaining grounded types of this root type in the same \
schema; an empty "types" list is the right answer if none remains.
"""

# ------------------------------------------------------------------------------------------
# Task B: the is-a edges of Task A's taxonomy, weighted by token likelihood (the user's design of
# 2026-12-21). The questions follow the taxonomy of Task A's output: one parent type Y at a time,
# from each root type down, the types X directly under Y are listed under one-character labels,
# and the weight of an edge is read from the tokens of the answer.
#
# The statement of an edge is "One kind of 'Y' is 'X'" (the user's wording of 2026-12-22, in
# place of "'X' is a 'Y'"). It means the same, X is-a Y, and puts the child type last: the
# likelihood of the edge is then the likelihood of the token that follows "One kind of 'Y' is".
# The API returns the distribution of one next token only, and the name of a type takes several
# tokens that it may share with its siblings, so the one-character label of X stands for its
# name at that position. Two answer forms share the system message:
# - "choice" (the default): the answer is made to start with the sentence "One kind of 'Y' is ["
#   and the label of one child type is the next token. The weight of an edge is the probability
#   of its label at that token, renormalised over the labels of the question. There is no other
#   option, so the weights of the types under one parent sum to 1.
# - "each": every statement is marked true or false, and the weight of an edge is the probability
#   of `true` at the token that writes its value. Each edge has its own weight between 0 and 1.
#
# The texts follow DeepSeek's API documentation (api-docs.deepseek.com, read 2026-12-21 and
# 2026-12-22):
# - Context caching: a request reads from the cache only a prefix that fully matches a stored
#   prefix unit, and a prefix shared by several requests is stored as a unit. The system message
#   (these instructions, the corpus, the whole output of Task A) is therefore byte-identical in
#   every call, in both answer forms, and everything that varies comes after it.
# - Log probabilities: `logprobs` returns the log probability of each output token and
#   `top_logprobs` at most 20 alternatives at each position; a token outside them is reported as
#   -9999.0. Only generated tokens are covered: the text of a prefix gets none (checked on
#   2026-12-22 for chat prefix completion and for FIM completion, where `echo` cannot be combined
#   with `logprobs`). Labels are one character and the values are the JSON literals true and
#   false, so that what is read is a single token. In the "choice" form a question carries at
#   most 19 child types, so that every label fits in the alternatives of one position.
# - Chat prefix completion (beta), used by "choice": the last message is an assistant message
#   with `prefix: true`. It holds the sentence up to the opening bracket, so the label is the
#   first token generated.
# - JSON Output (`response_format` json_object), used by "each": the prompt must contain the
#   word "json" and show the format, and an empty answer is asked again. The format shown holds
#   placeholders, not values, so that no value is favoured.
# - Thinking mode is on by default and makes `temperature` ineffective; the runner disables it, so
#   the answer starts at once, and leaves temperature at the default 1.0. At temperature 0 the
#   API reports 0.0 for the written token and -9999.0 for every alternative.
# ------------------------------------------------------------------------------------------
TASK_B_EDGE_INSTRUCTIONS = """\
You are an expert taxonomist of crypto-asset and distributed-ledger (DLT) terminology, \
working across law, financial regulation and computer science.

You are given two things. The first is a corpus (<context_corpus>) of documents: each \
<document> has an integer index and metadata (document type, jurisdiction, title, year) and \
is split into <section label="..."> blocks. The second, after the corpus, is the output of \
Task A (<type_catalogue>): the types that Task A extracted from that corpus with citations, \
listed under their root types. For each type it gives the id, the name, a definition (the \
nearest broader class in plain words and the property that sets the type apart), the terms \
by which sources name it, and its facet questions (the questions by which the corpus \
divides it into narrower types). The catalogue fixes the nodes: you add no type and change \
none. The corpus is your only source of truth about how the types relate: use outside \
knowledge only to recognise what the corpus says.

Task A's output is read as a taxonomy. Every type sits under the broader class that its \
definition names, and under its root type when the definition names no other type of the \
catalogue. Your task, Task B, weighs the is-a edges of that taxonomy, from each root type \
down through every type that has types under it. An edge is the statement "One kind of 'Y' \
is 'X'": the child type X is a kind of the parent type Y. One parent type Y at a time, you \
are shown the types X that sit directly under Y, each under a one-character label, and you \
answer about them in the form the question sets out. The weight of an edge is the \
likelihood of its statement, and it is read from the tokens of your answer. You never state \
a weight or a probability.

Definitions:
- A TYPE is a class of things. "One kind of 'Y' is 'X'" (X IS-A Y) means that every thing \
of type X is also a thing of type Y: X is a kind of Y.
- A ROOT TYPE is the most general type of its part of the catalogue: every other type \
listed with it is a kind of it, directly or through other types.
- X is DIRECTLY under Y when X is a kind of Y and no other type Z of the catalogue lies \
between them, with X a kind of Z and Z a kind of Y.

How the weights are used. Content tagged with a type counts under every type above it, and \
a search is narrowed by walking down the taxonomy: a facet question of a type is asked and \
the answer is one of the types directly under it. The weights say how firmly each type \
belongs under its parent. A type that is merely related to the parent, or that belongs \
under a narrower type, should receive little weight.

Tests for "One kind of 'Y' is 'X'":
- Subsumption: the membership test of X implies that of Y. Every thing that passes X's \
definition passes Y's, and the corpus defines or uses X as a kind of Y.
- Facet: X answers one of Y's facet questions, or would be an answer to a question by which \
the corpus divides the things of type Y.
- Directness: no other type of the catalogue lies between X and Y.

Is-a is the only relation of the taxonomy, and it is directional and not reflexive: two \
types that are related in another way are not in an is-a relation. That covers a part and \
its whole, a thing and its attribute, a cause and its consequence, a rule and the class it \
applies to, an actor and the asset it issues or the service it provides, and two types that \
merely concern the same topic or come from the same source.

Judge each type by the corpus and the definitions, never by its label or its place in the \
list.
"""

# The output of Task A in the system message, after the corpus: every root type with its types,
# one JSON record per line, in the order Task A wrote them. No record names its parent.
TASK_B_EDGE_CATALOGUE_HEADER = """\
<type_catalogue source="Task A output, extracted from the corpus above" root_types="{n_roots}" types="{n_types}">
Each <root_type> block lists a root type, in its first record, and then the types that are \
kinds of it. One JSON record per line.
"""
TASK_B_EDGE_ROOT_HEADER = '<root_type id="{root_id}" name="{root_name}">\n'
TASK_B_EDGE_ROOT_FOOTER = "\n</root_type>\n"
TASK_B_EDGE_CATALOGUE_FOOTER = "</type_catalogue>\n"

# The statement whose likelihood is the weight of an edge: the child type X stands last.
TASK_B_STATEMENT = "One kind of '{y}' is '{x}'"
# The same sentence up to the child, ending with the opening bracket of the label that stands
# for X. The "choice" form sends it as the start of the answer, so the label is the next token.
TASK_B_OPENING = "One kind of '{y}' is ["
# How a child type is listed. "choice": the label in brackets, as it is written in the sentence,
# then the name, the id and the definition of X. "each": the label and the statement, then the
# id and the definition of X.
TASK_B_CHILD = "[{label}] '{name}' ({id}): {definition}"
TASK_B_OPTION = "{label}. {statement}\n   X: [{id}] {definition}"
TASK_B_SHOWN = ", of which this question shows {m}"

# "choice": one call per parent type, per group of at most 18 of its child types, and per order
# of the list. The answer is made to start with {opening} (chat prefix completion), so the label
# is the first token generated; nothing else is asked for, since only that token is read. The
# text is the first Task B prompt of run v1 (prompts_v1.TASK_B_PROMPT) rewritten for this form
# at the user's request of 2026-12-22: the relation, the types in question, the evidence, the
# form of the answer, the rules. It differs in direction (the child types of one parent, where
# v1 asked for the parents of one child) and in that the model writes no probability.
TASK_B_EDGE_CHOICE = """\
Task B: complete one sentence about a type of the taxonomy.

"One kind of 'Y' is 'X'" between two types means that X is-a Y: Y is a more general class \
of which X is a kind, every thing of type X is also a thing of type Y, and X answers a \
question by which the corpus divides the things of type Y. The relation is directional and \
not reflexive.

PARENT TYPE (Y):
{parent}

CHILD TYPES (X): the {n} types that Task A's output places directly under Y{shown}. Each \
line gives a one-character label in brackets, then the name, the id and the definition of \
the type. Labels are case-sensitive, and a label stands for the name of its type:
{options}

Complete the sentence below with the label of one child type, using the corpus as the only \
evidence of how the sources relate these types. More than one child type is usually a kind \
of Y. Apply the tests to every child type and write the label of the one that passes them \
most clearly: the type X that the sources most plainly define or use as a kind of Y, with \
no other type between them. Return the sentence and nothing else:

{opening}<label>]

Rules: the brackets hold exactly one label from CHILD TYPES. Do not state probabilities and \
do not explain. The weight of every child type is the likelihood of its label as the next \
token after "{opening}", so the weights of the child types of Y sum to 1.
"""

# "each": one call per parent type, per group of at most 18 of its child types, and per order of
# the statements. The answer is a JSON object (JSON Output mode) with one key per label. The
# probability of `true` at the token that writes a value is the weight of that statement's edge.
TASK_B_EACH_FORMAT = '"{label}": <true or false>'
TASK_B_EDGE_EACH = """\
Task B: weigh the is-a edges under one type.

PARENT TYPE (Y):
{parent}

STATEMENTS: each line states that one type X is a kind of Y, and has a one-character label; \
labels are case-sensitive. The line under a statement gives the id and the definition of X. \
Task A's output places {n} types directly under Y{shown}:
{options}

Apply the tests to each statement on its own, using the corpus as the evidence of how the \
sources relate these types, and decide whether it is true. A statement is true when X is a \
kind of Y and no other type of the catalogue lies between them. It is false when X is \
merely related to Y, or is a kind of Y only through a narrower type. Return a single JSON \
object and nothing else, with every label as a key, in the order of the list, and the JSON \
literal true or false as its value:

{{{format}}}

Rules: give a value for every label and add no other key. Do not state probabilities and do \
not explain: the weight of every statement is read from the value you write for it. Output \
valid JSON only.
"""

TASK_B_EDGE_PROMPTS = {"choice": TASK_B_EDGE_CHOICE, "each": TASK_B_EDGE_EACH}
