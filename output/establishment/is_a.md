# Task B output: is-a DAG of term types

Each child's weights over its candidate parents sum to 1 (the model's `none` entry is removed and recorded as P(none)). Every weighted edge is kept unless it would close a cycle; edges are taken greedily by weight, so a mutual pair resolves to the stronger direction. The first kept parent is the tree position; further parents appear as *also under*. Roots have no kept parent. Full distributions: `output/is_a.json`; DAG as nodes/edges/metrics: `output/taxonomy_dag.json`, `output/is_a.dot`; metrics when hiding edges below a weight: `output/dag_metrics.json`.

**Overall.** 93 nodes, 174 is-a edges, 8 roots, 41 leaves, max depth 6; information gain 48.80 bits total, 2.72 bits per descent; AUC 0.747, expected depth 2.02; effective leaves 29.1, 27 leaves hold 90% of descents.
Edges dropped to keep the graph acyclic: 48.

## asset

21 nodes, 48 is-a edges, 1 roots, 8 leaves, max depth 6; information gain 13.25 bits total, 4.48 bits per descent; AUC 0.653, expected depth 2.58; effective leaves 6.0, 6 leaves hold 90% of descents.

- Crypto-asset definitional criteria `crypto_asset_scope_criteria`  (root); IG 3.16 bits
  - Fungibility `fungibility`  (w=1.00); IG 0.70 bits
  - Central bank digital currency status `central_bank_digital_currency`  (w=1.00)
  - Recording and cryptographic linkage `digital_asset_recording`  (w=1.00); IG 1.00 bits
  - Convertible virtual currency (CVC) status `convertible_virtual_currency_status`  (w=0.99); also under `crypto_asset_function` (p=0.01)
  - Native asset versus token standard `native_vs_token_standard`  (w=0.63); also under `digital_asset_recording` (p=0.10), `fungibility` (p=0.08), `crypto_asset_function` (p=0.06); IG 0.36 bits
  - Economic function of the asset `crypto_asset_function`  (w=0.62); IG 2.33 bits
    - Source of yield `yield_source`  (w=0.91); also under `centralisation_level` (p=0.07)
      - Yield distribution mechanism `yield_distribution_mechanism`  (w=0.98); also under `crypto_asset_function` (p=0.02)
    - Legal classification of crypto-asset `legal_classification_status`  (w=0.85); also under `crypto_asset_scope_criteria` (p=0.15); IG 1.85 bits
      - Payment stablecoin / e-money / ART regulatory class `stablecoin_regulatory_class`  (w=0.92)
        - Reference asset type `asset_reference_type`  (w=0.82); also under `legal_classification_status` (p=0.18)
          - Reference currency for stablecoin peg (currency vs other) `native_vs_stable_price_reference_asset_currency`  (w=1.00)
    - Ancillary asset and network token status `ancillary_asset_status`  (w=0.48); also under `issuer_presence` (p=0.34), `legal_classification_status` (p=0.10), `crypto_asset_scope_criteria` (p=0.06), `centralisation_level` (p=0.02)
    - Form of holder claim `claim_form`  (w=0.37); also under `tokenisation_form` (p=0.36), `legal_classification_status` (p=0.25), `crypto_asset_scope_criteria` (p=0.01); IG 0.80 bits
  - Tokenisation form `tokenisation_form`  (w=0.43); also under `native_vs_token_standard` (p=0.31), `crypto_asset_function` (p=0.13), `digital_asset_recording` (p=0.11), `fungibility` (p=0.02); IG 0.84 bits
    - Wrapped / cross-chain representation `wrapped_or_bridged_asset`  (w=0.98); also under `native_vs_token_standard` (p=0.02)
  - Issuer identifiability `issuer_presence`  (w=0.31); also under `legal_classification_status` (p=0.13), `crypto_asset_function` (p=0.04); IG 0.94 bits
    - Centralisation of control `centralisation_level`  (w=0.97); also under `crypto_asset_scope_criteria` (p=0.02), `legal_classification_status` (p=0.02); IG 1.27 bits
      - Redemption mechanism `redemption_mechanism`  (w=0.91); also under `claim_form` (p=0.09)
      - Hosted versus unhosted (self-hosted) wallet `unhosted_vs_hosted_wallet`  (w=0.82); also under `crypto_asset_scope_criteria` (p=0.13), `claim_form` (p=0.03), `issuer_presence` (p=0.02)

## technology

24 nodes, 43 is-a edges, 2 roots, 7 leaves, max depth 6; information gain 12.50 bits total, 2.49 bits per descent; AUC 0.605, expected depth 2.87; effective leaves 5.1, 5 leaves hold 90% of descents.

- Data classification (traffic, content, subscriber) `traffic_and_subscriber_data_class`  (root)
  - Information and communications technology system `ict_system_scope`  (w=1.00); IG 1.40 bits
    - DLT data structure (blockchain vs non-chain DLT) `dlt_architecture`  (w=0.23); also under `dlt_network_access_scope` (p=0.02), `smart_contract_definition_scope` (p=0.02); IG 0.44 bits
      - Ledger storage model (what is stored on chain) `ledger_storage_model`  (w=1.00)
    - Smart contract / distributed ledger application scope `smart_contract_definition_scope`  (w=0.10); IG 1.65 bits
      - Smart contract / script language expressiveness `script_language_expressiveness`  (w=0.95)
        - Interoperability and intraoperability `interoperability_type`  (w=0.98); also under `smart_contract_definition_scope` (p=0.02)
      - Source code openness `code_license_openness`  (w=0.85); also under `governance_model` (p=0.15)
      - Software architecture (monolithic vs polylithic) `software_architecture`  (w=0.46); also under `code_license_openness` (p=0.28), `governance_model` (p=0.13), `dlt_architecture` (p=0.10), `interoperability_type` (p=0.04)
- Network topology and node roles `network_topology`  (root); IG 1.75 bits
  - Node / DLT network node role `ledger_node_role`  (w=1.00); IG 1.48 bits
    - Wallet storage mode (hot or cold) `wallet_type_storage`  (w=0.46); also under `ict_system_scope` (p=0.40), `network_topology` (p=0.05), `digital_identity_layer` (p=0.05), `ledger_access_permission` (p=0.04)
  - Consensus mechanism `consensus_mechanism`  (w=0.50); also under `ledger_node_role` (p=0.18), `ledger_access_permission` (p=0.15); IG 0.96 bits
    - Finality of agreement `consensus_finality`  (w=1.00)
    - Validator reward mechanism `reward_mechanism`  (w=0.62); also under `ledger_node_role` (p=0.31)
      - Transaction fee regime `fee_structure`  (w=1.00)
        - Native asset presence and type `native_asset_type`  (w=0.01)
          - Asset supply management (monetary policy) `asset_supply_policy`  (w=1.00)
  - Ledger access and permissioning `ledger_access_permission`  (w=0.18); IG 2.13 bits
    - Ledger scope: open or closed access by design `dlt_network_access_scope`  (w=1.00); IG 0.98 bits
    - Identity layer and onboarding `digital_identity_layer`  (w=0.76); also under `governance_model` (p=0.11), `dlt_network_access_scope` (p=0.03); IG 0.27 bits
      - Privacy and anonymity features `privacy_enhancement`  (w=0.93); also under `ledger_access_permission` (p=0.07)
    - Governance model of a DLT system `governance_model`  (w=0.32); also under `network_topology` (p=0.01); IG 1.44 bits
      - Decentralised system certification `decentralised_system_status`  (w=0.78); also under `ledger_access_permission` (p=0.11), `network_topology` (p=0.10)

## actor

19 nodes, 36 is-a edges, 1 roots, 11 leaves, max depth 4; information gain 8.84 bits total, 3.94 bits per descent; AUC 0.783, expected depth 1.37; effective leaves 9.6, 9 leaves hold 90% of descents.

- Ecosystem participant role `ecosystem_participant_role`  (root); IG 3.46 bits
  - Infrastructure provider type `infrastructure_provider_type`  (w=1.00)
  - Operator of crypto-asset arrangement `crypto_asset_operator`  (w=1.00); IG 0.73 bits
  - Related person and affiliated person status `related_person_affiliation`  (w=1.00)
  - Validator operation capacity (who may run a node) `consensus_participant_validator_capacity`  (w=1.00)
  - Consumer or retail versus professional user `consumer_vs_professional_status`  (w=0.97); also under `service_provider_status` (p=0.03)
  - Crypto-asset service provider or VASP status `service_provider_status`  (w=0.91); IG 3.25 bits
    - Financial institution status for AML `regulatory_perimeter_fi_status`  (w=0.98); also under `ecosystem_participant_role` (p=0.02); IG 0.64 bits
    - Control or sufficient influence over DeFi arrangement `decentralised_control_status_actor`  (w=0.95); also under `ecosystem_participant_role` (p=0.04), `crypto_asset_operator` (p=0.01)
    - Principal or agent role in transaction `actor_role_in_service`  (w=0.84); also under `ecosystem_participant_role` (p=0.16)
    - Trading venue type `exchange_venue_type`  (w=0.75); also under `ecosystem_participant_role` (p=0.25)
    - Jurisdictional regime and home or host state `regulatory_regime_scope_jurisdictional`  (w=0.72)
    - Address linkage to service provider `self_hosted_address_status`  (w=0.69); also under `custodian_or_custody_model` (p=0.27), `unhosted_custody_control_policy` (p=0.03), `regulatory_perimeter_fi_status` (p=0.01)
    - Offshore VASP status (activity-based or location-based) `offshore_vasp_status`  (w=0.65); also under `regulatory_regime_scope_jurisdictional` (p=0.35)
    - Originator and beneficiary role `party_role_transfer`  (w=0.60); also under `ecosystem_participant_role` (p=0.39), `actor_role_in_service` (p=0.02)
  - Stablecoin issuer model `stablecoin_issuer_model`  (w=0.89); also under `service_provider_status` (p=0.06), `crypto_asset_operator` (p=0.05), `regulatory_perimeter_fi_status` (p=0.01)
  - Pooled investment vehicle structure `fund_or_pooled_vehicle`  (w=0.62); also under `service_provider_status` (p=0.20), `regulatory_perimeter_fi_status` (p=0.18)
  - Custody model `custodian_or_custody_model`  (w=0.39); also under `service_provider_status` (p=0.18); IG 0.75 bits
    - Permitted control over client assets (unilateral vs multi-party control) `unhosted_custody_control_policy`  (w=1.00)

## activity

10 nodes, 12 is-a edges, 2 roots, 5 leaves, max depth 4; information gain 4.04 bits total, 1.58 bits per descent; AUC 0.671, expected depth 1.82; effective leaves 4.5, 4 leaves hold 90% of descents.

- Offer and issuance method (token distribution) `offer_and_issuance_method`  (root); IG 1.00 bits
  - Minting mechanism `minting_mechanism`  (w=1.00)
  - Public offer or private placement `decentralised_or_centralised_offer_model`  (w=1.00)
- Money transmission (acceptance and transmission of value) `regulated_transmission_of_value`  (root); IG 1.20 bits
  - Crypto-asset service type `crypto_asset_service_type`  (w=0.87); IG 1.83 bits
    - Staking arrangement (self, delegated, custodial, liquid) `staking_arrangement`  (w=1.00)
    - Nexus to jurisdiction (services offered in jurisdiction) `service_location_nexus`  (w=0.98); also under `regulated_transmission_of_value` (p=0.02)
    - Transfer of crypto-assets (travel rule scope) `transfer_of_crypto_assets`  (w=0.59); also under `payment_or_transfer_service` (p=0.38), `regulated_transmission_of_value` (p=0.03)
      - Peer-to-peer (P2P) transaction `transaction_type_p2p`  (w=1.00)
  - Payment service and funds transfer `payment_or_transfer_service`  (w=0.75); also under `crypto_asset_service_type` (p=0.24)

## obligation_or_risk

19 nodes, 35 is-a edges, 2 roots, 10 leaves, max depth 4; information gain 10.18 bits total, 2.61 bits per descent; AUC 0.774, expected depth 1.40; effective leaves 8.1, 8 leaves hold 90% of descents.

- Anti-money laundering obligations `aml_obligations_applicability`  (root); IG 2.94 bits
  - Illicit finance risk category `risk_type_illicit_finance`  (w=1.00); IG 0.82 bits
    - Freezing and blocking capability `sanctions_and_freezing_capability`  (w=0.60); also under `aml_obligations_applicability` (p=0.35), `virtual_asset_property_status` (p=0.04)
  - Exemption from MSB status `regulated_status_cvc_mst_exemption`  (w=1.00)
  - Tax reporting obligation status (CARF) `tax_reporting_status`  (w=1.00)
  - Anonymity-enhancing crypto-asset status `anonymity_enhancing_status`  (w=0.97); also under `risk_type_illicit_finance` (p=0.03)
  - Virtual assets as property or proceeds of crime `virtual_asset_property_status`  (w=0.95); also under `risk_type_illicit_finance` (p=0.01); IG 0.27 bits
    - Serious crime threshold for predicate offences `serious_crime_threshold`  (w=0.94); also under `risk_type_illicit_finance` (p=0.06)
  - Safeguarding and custody obligation `custody_safeguarding_obligation`  (w=0.92); also under `prudential_classification_group` (p=0.05)
  - ICT and operational resilience risk `operational_resilience_risk`  (w=0.60); also under `prudential_classification_group` (p=0.37), `custody_safeguarding_obligation` (p=0.04)
- MiFID financial instrument status `financial_instrument_status`  (root); IG 1.67 bits
  - Excluded instrument category (EU scope exclusions) `excluded_instrument_category`  (w=0.99); also under `securities_status_digital_asset` (p=0.01)
  - Traditional finance analogue `tradfi_analogue`  (w=0.71); also under `securities_status_digital_asset` (p=0.18), `investment_contract_howey` (p=0.08), `prudential_classification_group` (p=0.03)
  - Security status of digital asset (US exclusions) `securities_status_digital_asset`  (w=0.54); IG 1.47 bits
    - Investment contract (Howey) criteria `investment_contract_howey`  (w=1.00); IG 0.59 bits
    - Yield or interest on stablecoin `stablecoin_interest_restriction`  (w=0.78); also under `redemption_risk_criteria` (p=0.14), `prudential_classification_group` (p=0.05), `investment_contract_howey` (p=0.01), `financial_instrument_status` (p=0.01)
  - Prudential classification group (Basel) `prudential_classification_group`  (w=0.03); also under `securities_status_digital_asset` (p=0.03); IG 1.77 bits
    - Redemption and reserve adequacy `redemption_risk_criteria`  (w=1.00); IG 0.66 bits
    - Settlement finality and legal enforceability `settlement_finality_legal_test`  (w=0.97); also under `redemption_risk_criteria` (p=0.03)
