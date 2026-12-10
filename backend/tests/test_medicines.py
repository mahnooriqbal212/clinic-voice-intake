"""Tests for the medicine-name normalizer (no model calls)."""

import pytest

from app.agent.medicines import (
    BRAND_TO_GENERIC,
    KNOWN_NAMES,
    clean_medicine_name,
    find_generic,
    medicine_key,
    normalize_medicine,
)
from app.agent.schemas import MatchKind, MedicineMention


@pytest.mark.parametrize(
    ("said", "cleaned"),
    [("Panadol 500mg Tablet", "panadol"), ("BRUFEN syrup", "brufen"), ("Risek 20 mg ki goli", "risek ki"),
     ("پیناڈول", ""), ("  Panadol   Extra ", "panadol extra")],
)
def test_names_are_cleaned_of_doses_forms_and_other_scripts(said, cleaned):
    assert clean_medicine_name(said) == cleaned


def test_every_known_name_is_already_clean():
    assert all(clean_medicine_name(name) == name for name in KNOWN_NAMES)


@pytest.mark.parametrize(
    ("said", "generic"),
    [("Panadol", "paracetamol"), ("panadol 500mg tablet", "paracetamol"), ("Panadol Extra", "paracetamol + caffeine"),
     ("Augmentin", "amoxicillin + clavulanic acid"), ("paracetamol", "paracetamol"),
     ("Acetaminophen", "paracetamol"), ("insulin", "insulin")],
)
def test_known_names_match_exactly(said, generic):
    assert find_generic(clean_medicine_name(said)) == (generic, MatchKind.EXACT)


@pytest.mark.parametrize(
    ("said", "generic"),
    [("panadole", "paracetamol"), ("Ciproxen", "ciprofloxacin"), ("Panadol CF", "paracetamol"),
     ("Risek ki goli", "omeprazole")],
    ids=["spelling slip", "spelling slip 2", "brand family", "extra word"],
)
def test_near_names_are_close_matches_for_the_doctor_to_confirm(said, generic):
    assert find_generic(clean_medicine_name(said)) == (generic, MatchKind.CLOSE)


@pytest.mark.parametrize("said", ["Xyzolam", "pills", "پیناڈول", "avel", "", "blue tablet"])
def test_unknown_names_are_never_guessed(said):
    assert find_generic(clean_medicine_name(said)) == (None, MatchKind.NOT_RECOGNISED)


def test_short_names_must_match_exactly():
    assert find_generic("avil") == ("pheniramine", MatchKind.EXACT)
    assert find_generic("avel")[1] is MatchKind.NOT_RECOGNISED


def test_normalized_medicine_keeps_the_patients_words():
    medicine = normalize_medicine(MedicineMention(name="Panadol 500mg", dose="2 goli", how_often="din mein 3 baar"))
    assert (medicine.as_said, medicine.generic, medicine.match) == ("Panadol 500mg", "paracetamol", MatchKind.EXACT)
    assert (medicine.dose, medicine.how_often) == ("2 goli", "din mein 3 baar")


def test_unknown_medicine_is_stored_as_said():
    medicine = normalize_medicine(MedicineMention(name="neeli wali goli"))
    assert (medicine.as_said, medicine.generic, medicine.match) == ("neeli wali goli", None, MatchKind.NOT_RECOGNISED)


def test_the_same_medicine_said_differently_has_one_key():
    first = normalize_medicine(MedicineMention(name="Panadol 500mg"))
    second = normalize_medicine(MedicineMention(name="panadol tablet"))
    assert medicine_key(first) == medicine_key(second) == "panadol"
    assert medicine_key(normalize_medicine(MedicineMention(name="پیناڈول"))) == "پیناڈول"


def test_brand_list_has_no_combination_marked_as_a_single_generic():
    single = {brand for brand, generic in BRAND_TO_GENERIC.items() if "+" not in generic}
    assert all(KNOWN_NAMES[BRAND_TO_GENERIC[brand]] == BRAND_TO_GENERIC[brand] for brand in single)
