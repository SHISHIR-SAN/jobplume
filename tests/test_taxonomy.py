"""Title taxonomy / parser tests — the contract in docs/03-design/title-taxonomy.md."""
from jobpipeline.taxonomy import Taxonomy, years_required


tax = Taxonomy()


def test_assistant_manager_client_success_ai_data():
    p = tax.parse("Assistant Manager – Client Success (AI Data)")
    assert p.band == "lead_manager", p.band
    assert p.function == "customer_success", p.function
    assert p.domain == "ai_data_annotation", p.domain
    assert p.parsed


def test_data_annotator_is_annotation_mid():
    p = tax.parse("Data Annotator", "Outlier")
    assert p.function == "ai_training_annotation"
    assert p.band == "mid"


def test_senior_data_engineer_is_aspirational_function():
    p = tax.parse("Senior Data Engineer", "Acme")
    assert p.function == "data_engineering"
    assert p.band == "senior"
    assert p.function_score == 1.0

def test_senior_data_scientist_is_rejected_by_anti_function():
    p = tax.parse("Senior Data Scientist", "Acme")
    assert p.function is None
    assert p.function_score == 0.0


def test_customer_success_at_ai_company_gets_domain_boost():
    p = tax.parse("Customer Success Manager", "Scale AI")
    assert p.function == "customer_success"
    assert p.domain == "ai_data_annotation"
    assert p.domain_score > 0.5


def test_longest_seniority_token_wins():
    assert tax.match_band("Team Lead") == "lead_manager"
    assert tax.match_band("Assistant Manager") == "lead_manager"
    assert tax.match_band("Deputy Manager") == "lead_manager"
    assert tax.match_band("Junior Analyst") == "entry"
    assert tax.match_band("Senior Quality Analyst") == "senior"


def test_associate_maps_to_entry():
    assert tax.match_band("Customer Success Associate") == "entry"


def test_qa_and_ops_functions():
    assert tax.parse("Quality Assurance Analyst").function == "qa_quality"
    assert tax.parse("Operations Manager").function == "operations"
    assert tax.parse("KYC Analyst").function == "kyc_transactions"
    assert tax.parse("Business Development Executive").function == "inside_sales_bd"


def test_years_required():
    assert years_required("You need 5+ years of experience") == (5, 99)
    assert years_required("3-6 years of relevant experience") == (3, 6)
    assert years_required("minimum 8 years") == (8, 99)
    assert years_required("no experience needed") is None


def test_entry_level_override_is_entry():
    assert tax.match_band("Entry Level Market Specialist") == "entry"
    assert tax.match_band("Entry-Level Analyst") == "entry"


def test_generic_training_word_is_not_annotation():
    # "Training Manager" is an L&D / ops role, not AI data annotation.
    assert tax.parse("Training Manager").function is None
    assert tax.parse("AI Trainer").function == "ai_training_annotation"
    assert tax.parse("Data Labeling Specialist").function == "ai_training_annotation"
