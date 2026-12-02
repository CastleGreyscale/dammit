from __future__ import annotations


def test_table_loads(ucs):
    assert len(ucs.rows) == 753
    assert len(ucs.categories()) == 82
    door = ucs.lookup("DOORWood")
    assert (door.category, door.subcategory) == ("DOORS", "WOOD")
    assert ucs.lookup("doorwood") is door        # case-insensitive fallback
    assert ucs.lookup_pair("doors", "wood") is door
    assert ucs.lookup("NOPE") is None


def test_parse_full_name(ucs):
    n = ucs.parse_filename("/lib/DOORWood-Barn_Heavy Oak Slam_B00M_DOORS_take 2_alt.wav")
    assert n.catid == "DOORWood"
    assert n.user_category == "Barn"
    assert n.fx_name == "Heavy Oak Slam"
    assert n.creator_id == "B00M"
    assert n.source_id == "DOORS"
    assert n.user_data == "take 2_alt"


def test_parse_partial_and_non_ucs(ucs):
    n = ucs.parse_filename("WATRFlow_River Rapids.wav")
    assert (n.catid, n.fx_name, n.creator_id) == ("WATRFlow", "River Rapids", "")
    # A first block that isn't a real CatID must not be mistaken for one.
    assert ucs.parse_filename("Door_Slam_01.wav") is None
    assert ucs.parse_filename("rain on roof.wav") is None
