"""Source specifications: which part of each PDF goes into the corpus.

This is the single place that says what is extracted. Edit it to add a source
or move a boundary, then rerun `python -m taxonomy.corpus.build_corpus`.
SOURCES and PAPERS are the definitional sections (both corpus profiles); EXTENDED
lists the further parts that only the extended profile adds after them.

Two kinds of range spec, used by pdf_text.select():
  (start_line, end_line, label)   1-indexed inclusive lines of plain `pdftotext`
                                  output (split on '\\n' only; form feeds are
                                  stripped so page breaks do not shift numbering)
  (start_regex, end_regex, label) first line matching start_regex up to (excluding)
                                  the next line matching end_regex. Used with
                                  `-layout` for the US bills, whose two-column
                                  line-number typesetting scrambles plain output.
Mixed int/regex pairs are allowed.
"""
from __future__ import annotations

Range = tuple[int | str, int | str, str]

END = r"(?!x)x"  # regex that never matches -> run to end of file

# Legal instruments in sources/legal/: (pdf stem, display title, layout_mode, [ranges])
# Display title is 'JURISDICTION | instrument name'.
SOURCES: list[tuple[str, str, bool, list[Range]]] = [
    ("EU_2023_MiCA Regulation 2023-1114", "EU | Regulation (EU) 2023/1114 Markets in Crypto-Assets (MiCA)", False,
     [(1609, 1898, "Articles 2-3: Scope and Definitions")]),
    ("EU_2024_AML Regulation 2024-1624", "EU | Regulation (EU) 2024/1624 Anti-Money Laundering Regulation (AMLR)", False,
     [(2391, 2795, "Article 2: Definitions")]),
    ("EU_2023_Transfer of Funds Regulation 2023-1113 (travel rule)", "EU | Regulation (EU) 2023/1113 Transfer of Funds (travel rule)", False,
     [(894, 1026, "Article 3: Definitions")]),
    ("EU_2022_DORA Regulation 2022-2554", "EU | Regulation (EU) 2022/2554 Digital Operational Resilience (DORA)", False,
     [(1610, 1839, "Article 3: Definitions")]),
    ("UK_2026_FSMA 2000 (Cryptoassets) Regulations (SI 2026-102)", "UK | FSMA 2000 (Cryptoassets) Regulations 2026 (SI 2026/102)", False,
     [(310, 348, "Regulation 2: Interpretation"),
      (1274, 1768, "Regulation 40: Amendment of the Regulated Activities Order (new cryptoasset specified activities, arts 9M-9Z, 88F-88G)")]),
    ("UK_2025_Reporting Cryptoasset Service Providers Regulations (SI 2025-744)", "UK | Reporting Cryptoasset Service Providers Regulations 2025 (SI 2025/744, CARF)", False,
     [(37, 95, "Regulations 2-3: Interpretation; UK reporting cryptoasset service provider")]),
    ("US_2026_CLARITY Act HR3633 (Senate-reported)", "US | Digital Asset Market Clarity Act, H.R. 3633 (Senate-reported, 2026)", True,
     # The Senate-reported print reproduces the House-passed text (Title I of which is
     # already captured from the House file) followed by the Senate Banking Committee
     # amendment in the nature of a substitute; only the substitute is taken here.
     [(r"^\s*\d*\s*SEC\. 2\. DEFINITIONS\.", r"^\s*\d*\s*TITLE I—RESPONSIBLE",
       "Senate Banking Committee substitute, Sec. 2: Definitions (ancillary asset, digital asset, distributed ledger, etc.)"),
      (r"^\s*\d*\s*SEC\. 105\. CHARACTERISTICS OF NETWORK TOKENS", r"^\s*\d*\s*SEC\. 106\. ",
       "Senate Banking Committee substitute, Sec. 105: Characteristics of network tokens")]),
    ("US_2025_CLARITY Act HR3633 (House-passed)", "US | Digital Asset Market Clarity Act, H.R. 3633 (House-passed, 2025)", True,
     [(r"^\s*\d*\s*SEC\. 101\. DEFINITIONS", r"^\s*\d*\s*SEC\. 105\. ", "Title I, Secs. 101-104: Definitions")]),
    ("US_2024_FIT21 HR4763 (House-passed)", "US | Financial Innovation and Technology for the 21st Century Act (FIT21), H.R. 4763 (House-passed, 2024)", True,
     [(r"^\s*\d*\s*SEC\. 101\. DEFINITIONS", r"^\s*\d*\s*SEC\. 105\. ", "Title I, Secs. 101-104: Definitions")]),
    ("US_2025_GENIUS Act (PL 119-27)", "US | GENIUS Act, Pub. L. 119-27 (2025)", True,
     [(r"^\s*SEC\. 2\. DEFINITIONS\.", r"^\s*SEC\. 3\. ", "Sec. 2: Definitions")]),
    ("US_2025_Executive Order 14178 Digital Financial Technology", "US | Executive Order 14178 Strengthening American Leadership in Digital Financial Technology (2025)", False,
     [(54, 90, "Sec. 2: Definitions")]),
    ("US_2025_PWG Digital Asset Markets Report", "US | President's Working Group on Digital Asset Markets Report (2025)", False,
     [(1075, 2334, "Chapter II: The Digital Asset Ecosystem (market participants, DeFi architecture, consensus, infrastructure providers)")]),
    ("US_2019_FinCEN CVC Guidance", "US | FinCEN Guidance FIN-2019-G001, Application of FinCEN Regulations to Convertible Virtual Currencies (2019)", False,
     [(119, 175, "Sec. 1.2.1: Definitions"),
      (302, 316, "Sec. 1.3: Convertible Virtual Currency (CVC)"),
      (617, 1269, "Secs. 4-5: Common CVC business models (P2P exchangers, wallets, kiosks, DApps, anonymity-enhanced CVC, trading platforms, ICOs, mining pools)")]),
    ("INTL_2021_FATF Updated Guidance Virtual Assets VASPs", "INTL | FATF Updated Guidance for a Risk-Based Approach to Virtual Assets and VASPs (2021)", False,
     [(1181, 2103, "Part Two: What is a virtual asset? What is a VASP? Scope of the definitions (incl. stablecoins, P2P, DeFi, NFTs)"),
      (5698, 5845, "Annex A: Recommendation 15, Interpretive Note and FATF Definitions; Glossary")]),
    ("INTL_2025_FATF Targeted Update VA VASP (6th)", "INTL | FATF Targeted Update on Implementation of the FATF Standards on VAs and VASPs, 6th (2025)", False,
     [(1392, 1644, "Section Two: ML/TF/PF Risks (stablecoins, unhosted wallets, offshore VASPs, DeFi)")]),
    ("INTL_2026_FATF Targeted Update VA VASP (7th)", "INTL | FATF Targeted Update on Implementation of the FATF Standards on VAs and VASPs, 7th (2026)", False,
     [(1402, 1675, "Section Two: ML/TF/PF Risks (stablecoins, P2P/unhosted wallets, offshore VASPs, DeFi)")]),
    ("INTL_2022_Basel Prudential Treatment of Cryptoasset Exposures", "INTL | Basel Committee SCO60 Prudential Treatment of Cryptoasset Exposures (2022)", False,
     [(365, 785, "SCO60.6-60.22: Classification conditions (Group 1a/1b/2a/2b cryptoassets)"),
      (2433, 2475, "SCO60.131: Definitions")]),
    ("INTL_2023_FSB High-level Recommendations Crypto-asset Activities", "INTL | FSB High-level Recommendations for the Regulation of Crypto-asset Activities and Markets (2023)", False,
     [(587, 651, "Glossary")]),
    ("INTL_2023_IOSCO Policy Recommendations Crypto and Digital Asset Markets", "INTL | IOSCO Policy Recommendations for Crypto and Digital Asset Markets (2023)", False,
     [(1634, 1715, "Annex A: Glossary of Relevant Terms and Definitions")]),
    ("INTL_2024_UN Convention against Cybercrime (A-RES-79-243)", "INTL | UN Convention against Cybercrime, A/RES/79/243 (2024)", False,
     [(260, 333, "Article 2: Use of terms")]),
    ("INTL_2001_CoE Budapest Convention on Cybercrime", "INTL | Council of Europe Convention on Cybercrime (Budapest Convention, 2001)", False,
     [(85, 119, "Article 1: Definitions")]),
]

# Extended profile (sources/context/taxonomy_corpus.txt, at most 850K tokens): further parts of
# the same legal PDFs, appended after the definitional sections of SOURCES, which stay first
# and unchanged in every document. All ranges are 1-indexed inclusive line numbers of the
# same `pdftotext` output as above (with `-layout` for the documents marked True in SOURCES),
# taken with pdftotext 26.04.0; build_corpus refuses ranges that overlap.
#
# Selection rule. Kept: the recitals, scope, classification, authorisation and conduct
# provisions of the instruments that are specific to crypto-assets, and the substantive
# chapters of the guidance and reports. Left out: supervisory powers, penalties,
# transitional and final provisions, consequential amendments, lists of infringements,
# jurisdiction status tables, country examples, consultation feedback and taxation. Of the
# three US market-structure bills, the full titles come from the most recent text (the
# Senate Banking Committee substitute) and Titles I-II of the House-passed CLARITY Act;
# FIT21 keeps its definitions only. The general instruments (AMLR, DORA, the two cybercrime
# conventions) keep their definitions, plus the AMLR chapter on anonymous instruments.
EXTENDED: dict[str, list[Range]] = {
    "EU_2023_MiCA Regulation 2023-1114": [
        (28, 1568, "Recitals"),
        (1569, 1608, "Title I, Article 1: Subject matter"),
        (1899, 2437, "Title II: Crypto-assets other than asset-referenced tokens or e-money tokens (Articles 4-15)"),
        (2438, 4226, "Title III: Asset-referenced tokens (Articles 16-47)"),
        (4227, 4681, "Title IV: E-money tokens (Articles 48-58)"),
        (4682, 6182, "Title V: Authorisation and operating conditions for crypto-asset service providers (Articles 59-85)"),
        (6183, 6412, "Title VI: Prevention and prohibition of market abuse involving crypto-assets (Articles 86-92)"),
        (9360, 9412, "Annex IV: Minimum capital requirements for crypto-asset service providers"),
    ],
    "EU_2024_AML Regulation 2024-1624": [
        (5636, 5740, "Chapter VIII: Measures to mitigate risks deriving from anonymous instruments (Articles 79-80)"),
    ],
    "EU_2023_Transfer of Funds Regulation 2023-1113 (travel rule)": [
        (813, 893, "Chapter I, Articles 1-2: Subject matter and scope"),
        (1299, 1543, "Chapter III: Obligations on crypto-asset service providers (Articles 14-22)"),
    ],
    "UK_2026_FSMA 2000 (Cryptoassets) Regulations (SI 2026-102)": [
        (349, 660, "Part 2, Chapter 1: Qualifying cryptoasset public offers and admissions to trading"),
        (661, 1196, "Part 2, Chapter 2: Market abuse in qualifying cryptoassets and related instruments"),
        (1197, 1272, "Part 2, Chapter 3: General provisions relating to cryptoasset designated activities"),
        (1769, 1797, "Part 3 (end): Amendment of the Regulated Activities Order, after new article 97"),
        (1798, 1955, "Part 4: Amendment of the Act"),
        (1956, 2120, "Part 5: Amendment of the Financial Promotion Order"),
        (2753, 2860, "Schedule 1: Offers not contravening the prohibition"),
        (2861, 3030, "Schedule 2: Exemptions"),
        (3031, 3093, "Explanatory Note"),
    ],
    "UK_2025_Reporting Cryptoasset Service Providers Regulations (SI 2025-744)": [
        (96, 187, "Part 2: Due diligence, record-keeping and reporting obligations"),
        (377, 418, "Schedule: Defined terms"),
        (419, 479, "Explanatory Note"),
    ],
    "US_2026_CLARITY Act HR3633 (Senate-reported)": [
        (9923, 13530, "Senate Banking Committee substitute, Title I: Responsible Securities Innovation (Secs. 101-104)"),
        (13618, 14262, "Senate Banking Committee substitute, Title I: Responsible Securities Innovation (Secs. 106-111)"),
        (15367, 16923, "Senate Banking Committee substitute, Title III: Responsible Innovation in Decentralized Finance (Secs. 301-313)"),
        (20050, 20748, "Senate Banking Committee substitute, Title VI: Protecting Software Developers and Software Innovation (Secs. 601-605)"),
    ],
    "US_2025_CLARITY Act HR3633 (House-passed)": [
        (1283, 1883, "Title I, Secs. 105-112: Rulemakings and expedited registration"),
        (1884, 3251, "Title II: Offers and Sales of Digital Commodities (Secs. 201-206)"),
    ],
    "US_2025_GENIUS Act (PL 119-27)": [
        (314, 425, "Sec. 3: Issuance and treatment of payment stablecoins"),
        (426, 1394, "Sec. 4: Requirements for issuing payment stablecoins"),
        (1395, 2153, "Secs. 5-7: Approval of subsidiaries of insured depository institutions; supervision and enforcement; State qualified payment stablecoin issuers"),
        (2154, 2475, "Secs. 8-9: Anti-money laundering protections and innovation"),
        (2476, 2798, "Secs. 10-13: Custody of reserves; insolvency proceedings; interoperability standards; rulemaking"),
        (2799, 3263, "Secs. 14-20: Study on non-payment stablecoins; reports; banking institutions; not securities or commodities; foreign issuers; disclosure; effective date"),
    ],
    "US_2025_Executive Order 14178 Digital Financial Technology": [
        (22, 53, "Preamble and Sec. 1: Policy"),
        (91, 254, "Secs. 3-7: Revocation of Executive Order 14067; President's Working Group; prohibition of central bank digital currencies; general provisions"),
    ],
    "US_2025_PWG Digital Asset Markets Report": [
        (518, 1072, "Chapter I: Introduction"),
        (2338, 3562, "Chapter III: Digital Asset Market Structure"),
        (4952, 5763, "Chapter V: Stablecoins and Payments"),
        (5764, 7019, "Chapter VI: Countering Illicit Finance"),
    ],
    "US_2019_FinCEN CVC Guidance": [
        (68, 118, "Sec. 1 (opening) and Sec. 1.1: Key concepts; Business model"),
        (176, 301, "Sec. 1.2 (remainder): Value that substitutes for currency"),
        (317, 616, "Secs. 2-3: General application of BSA regulations to money transmission; money transmission involving CVC"),
    ],
    "INTL_2021_FATF Updated Guidance Virtual Assets VASPs": [
        (283, 738, "Part One: Introduction"),
        (739, 1180, "Part Two (opening): Scope of FATF Standards, before the definitions of VA and VASP"),
        (2104, 4248, "Part Three: Application of FATF Standards to countries and competent authorities"),
        (4249, 4814, "Part Four: Application of FATF Standards to VASPs and other obliged entities"),
    ],
    "INTL_2025_FATF Targeted Update VA VASP (6th)": [
        (301, 444, "Introduction"),
    ],
    "INTL_2026_FATF Targeted Update VA VASP (7th)": [
        (61, 319, "Executive Summary and next steps"),
        (320, 463, "Introduction"),
    ],
    "INTL_2022_Basel Prudential Treatment of Cryptoasset Exposures": [
        (38, 256, "Introduction to the standard"),
        (257, 364, "SCO60 Introduction"),
        (786, 2432, "SCO60.23 onwards: Requirements for Group 1 and Group 2 cryptoassets (capital, liquidity, leverage ratio, exposure limit, risk management, supervisory review, disclosure)"),
    ],
    "INTL_2023_FSB High-level Recommendations Crypto-asset Activities": [
        (61, 586, "Introduction and Recommendations 1-9"),
    ],
    "INTL_2023_IOSCO Policy Recommendations Crypto and Digital Asset Markets": [
        (160, 248, "Executive Summary"),
        (580, 1633, "Chapters 1-9: Recommendations 1-18 with supporting guidance"),
        (2326, 2464, "Annex C: Overview of stablecoins, their roles and uses in crypto-asset markets"),
    ],
}

# Academic papers in sources/context/: (pdf stem, metadata, [ranges])
PAPERS: list[tuple[str, dict[str, str], list[Range]]] = [
    ("Taxonomy of Blockchain Technologies Principles of Identification and Classification",
     {"type": "taxonomy_framework", "title": "Taxonomy of Blockchain Technologies. Principles of Identification and Classification",
      "authors": "Paolo Tasca; Claudio J. Tessone", "year": "2018", "venue": "arXiv:1708.04872v2",
      "focus": "component-level taxonomy of blockchain architectures (consensus, transactions, native assets, extensibility, security, codebase, identity, fees)"},
     [(1, r"^REFERENCES$", "Body: Sections I-XII (introduction through conclusion)"),
      (r"^Appendix A: Blockchains Analysed", END, "Appendix A: Blockchains analysed for the taxonomy")]),
    ("Crypto-asset Taxonomy for Investors and Regulators",
     {"type": "taxonomy_framework", "title": "Crypto-asset Taxonomy for Investors and Regulators",
      "authors": "Xiao Zhang; Juan Ignacio Ibanez; Jiahua Xu", "year": "2026", "venue": "arXiv:2602.05098v1",
      "focus": "asset-level taxonomy: technical standard, centralisation, asset function, minting/yield/redemption mechanisms, legal classification (MiCAR), TradFi analogues"},
     [(1, r"^Table 2: TradFi analogues", "Sections 1-5: motivation, related work, methodology, taxonomy dimensions, dataclass and decision rules, mapping results (summary)"),
      (r"^6 Case studies, TradFi analogues", r"^References$", "Sections 6-7: case studies, TradFi analogues and regulatory implications; conclusion")]),
    ("DLT-Corpus - A Large-Scale Text Collection for the Distributed Ledger Technology Domain",
     {"type": "domain_corpus_paper", "title": "DLT-Corpus: A Large-Scale Text Collection for the Distributed Ledger Technology Domain",
      "authors": "Walter Hernandez Cruz; Peter Devine; Nikhil Vadgama; Paolo Tasca; Jiahua Xu", "year": "2026", "venue": "KDD '26",
      "focus": "construction of a DLT-domain text corpus (scientific literature, patents, social media); domain vocabulary and sub-domain coverage"},
     [(1, r"^Acknowledgements$", "Body: all sections (introduction through limitations)")]),
]

# Further papers in sources/context/, extended profile only: (pdf stem, metadata, [ranges]).
# They come after the legal instruments, as documents 25 onward, so that documents 1-24 keep
# the indexes they have in the definitions corpus and every earlier citation still verifies.
# Front matter, acknowledgements, endnotes, reference lists and appendices are left out.
# With these three papers every PDF of sources/context/ is in the extended corpus (added
# 2026-12-22 at the user's request, with the corpus held to build_corpus.TOKEN_LIMIT).
PAPERS_EXTENDED: list[tuple[str, dict[str, str], list[Range]]] = [
    ("An Anatomy of Crypto Enabled Cybercrimes",
     {"type": "domain_study", "title": "An Anatomy of Crypto-Enabled Cybercrimes",
      "authors": "Will Cong; Campbell Harvey; Daniel Rabetti; Zong-Yu Wu", "year": "2025", "venue": "Management Science 71(4)",
      "focus": "economics of ransomware; taxonomy of crypto-enabled cybercrimes (blackmail, frauds, hacks) and their scope, from on-chain data and scam reports"},
     [(r"^Abstract\. ", r"^Acknowledgments$", "Body: abstract and Sections 1-4 (overview, economics of ransomware, crypto-enabled cybercrimes and their taxonomy, conclusion)")]),
    ("Evolution of ESG-focused DLT research-An NLP analysis of the literature",
     {"type": "domain_study", "title": "Evolution of ESG-focused DLT research: An NLP analysis of the literature",
      "authors": "Walter Hernandez Cruz; Kamil Tylinski; Alastair Moore; Niall Roche; Nikhil Vadgama; Horst Treiblmaier; Jiangbo Shangguan; Paolo Tasca; Jiahua Xu",
      "year": "2025", "venue": "Quantitative Science Studies 6",
      "focus": "named-entity labelling of DLT publications under an extended Tasca-Tessone taxonomy with ESG categories; evolution of ESG-focused DLT research (consensus mechanisms, energy use)"},
     [(r"^Keywords: ", r"^ACKNOWLEDGMENTS$", "Body: abstract and Sections 1-6 (introduction, related work, methodology, evaluation, discussion, conclusion)")]),
    ("LATENT TAXONOMIES HOW PROPERTY INDUCTION DEVELOPS IN LANGUAGE MODEL PRE-TRAINING",
     {"type": "method_paper", "title": "Latent Taxonomies: How Property Induction Develops in Language Model Pre-training",
      "authors": "Jan Sobotka; Ekaterina Goliakova; Marcin Detyniecki; Antoine Bosselut; Xavier Renard", "year": "2026", "venue": "arXiv:2610.15836v1",
      "focus": "how language models come to generalise properties along a taxonomy of synthetic entities during pre-training; a study of language models ('token' here is a unit of text), with no crypto-asset or DLT subject matter"},
     [(r"^A BSTRACT$", r"^AI USE STATEMENT$", "Body: abstract and Sections 1-6 (introduction, experimental setup, results, related work, conclusion)")]),
]
