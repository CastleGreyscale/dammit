from __future__ import annotations

import pytest

from dammit.core.index.fields import derive_fields
from dammit.core.index.metadata import MetadataError, parse_ixml, read_metadata

from .conftest import bext_chunk, ixml_chunk, write_rf64, write_sf, write_wav


def test_wav_bext_ixml_info(tmp_path):
    p = write_wav(
        tmp_path / "a.wav", seconds=0.5, channels=2,
        bext=bext_chunk("Big door slam", originator="BOOM Library", coding_history="A=PCM,F=48000"),
        ixml=ixml_chunk({"CATID": "DOORWood", "FXNAME": "Slam Big", "KEYWORDS": "door slam"}),
        info={"INAM": "Door Slam", "ICMT": "info comment"},
    )
    m = read_metadata(p)
    assert (m.container, m.codec, m.sr, m.channels, m.bits) == ("wav", "pcm", 48000, 2, 16)
    assert m.frames == 24000
    assert m.duration == pytest.approx(0.5)
    assert m.description == "Big door slam"
    assert m.originator == "BOOM Library"
    assert m.origination_date == "2024-05-01 12:34:56"
    assert m.time_reference == 96000
    assert m.coding_history == "A=PCM,F=48000"
    assert m.ixml["USER.CATID"] == "DOORWood"
    assert m.ixml["PROJECT"] == "Test Project"
    assert m.tags["title"] == "Door Slam"
    assert m.tags["comment"] == "info comment"


def test_metadata_after_data_chunk(tmp_path):
    p = write_wav(tmp_path / "late.wav", bext=bext_chunk("late bext"), data_first=True)
    m = read_metadata(p)
    assert m.description == "late bext"
    assert m.frames == 24000


def test_rf64(tmp_path):
    p = write_rf64(tmp_path / "big.wav", seconds=0.25, channels=2, bext=bext_chunk("rf64 file"))
    m = read_metadata(p)
    assert m.container == "rf64"
    assert m.channels == 2
    assert m.frames == 12000
    assert m.description == "rf64 file"


def test_aiff_and_flac(tmp_path):
    a = read_metadata(write_sf(tmp_path / "x.aiff", "AIFF", seconds=0.5, channels=2))
    assert (a.container, a.sr, a.channels, a.bits, a.frames) == ("aiff", 44100, 2, 24, 22050)
    f = read_metadata(write_sf(tmp_path / "x.flac", "FLAC", seconds=0.5, subtype="PCM_16"))
    assert (f.container, f.sr, f.channels, f.bits, f.frames) == ("flac", 44100, 1, 16, 22050)


def test_not_audio(tmp_path):
    p = tmp_path / "junk.wav"
    p.write_bytes(b"\0" * 64)
    with pytest.raises(MetadataError):
        read_metadata(p)


def test_ixml_user_text_blob():
    xml = ixml_chunk(user_blob="CATEGORY=DOORS\nFXNAME: Wood Slam\nDESCRIPTION=a door").decode()
    d = parse_ixml(xml)
    assert d["USER.CATEGORY"] == "DOORS"
    assert d["USER.FXNAME"] == "Wood Slam"
    assert d["USER.DESCRIPTION"] == "a door"


def test_ixml_malformed_is_empty():
    assert parse_ixml("<BWFXML><USER>") == {}
    assert parse_ixml("") == {}


def test_derive_fields_ucs_filename_wins(tmp_path, ucs):
    p = write_wav(tmp_path / "DOORWood-Barn_Heavy Slam_B00M_DOORS_take2.wav",
                  bext=bext_chunk("Barn door slam"),
                  ixml=ixml_chunk({"CATID": "GUNPis", "LIBRARY": "Doors Vol 1"}))
    fl = derive_fields(read_metadata(p), p.name, ucs)
    assert fl.ucs_catid == "DOORWood"
    assert fl.ucs_source == "filename"
    assert (fl.ucs_category, fl.ucs_subcategory) == ("DOORS", "WOOD")
    assert fl.user_category == "Barn"
    assert fl.fx_name == "Heavy Slam"
    assert fl.creator_id == "B00M"
    assert fl.source_id == "DOORS"
    assert fl.description == "Barn door slam"
    assert fl.library == "Doors Vol 1"


def test_derive_fields_ixml_fallbacks(tmp_path, ucs):
    p = write_wav(tmp_path / "door_01.wav",
                  ixml=ixml_chunk({"CATEGORY": "DOORS", "SUBCATEGORY": "WOOD",
                                   "DESCRIPTION": "creaky door"}))
    fl = derive_fields(read_metadata(p), p.name, ucs)
    assert fl.ucs_catid == "DOORWood"
    assert fl.ucs_source == "ixml-pair"
    assert fl.description == "creaky door"
    assert fl.fx_name == "door_01"

    p2 = write_wav(tmp_path / "x.wav", ixml=ixml_chunk({"CATEGORY": "Spooky Stuff"}))
    fl2 = derive_fields(read_metadata(p2), p2.name, ucs)
    assert fl2.ucs_catid == ""
    assert fl2.ucs_category == "SPOOKY STUFF"
    assert fl2.ucs_source == "ixml-free"
