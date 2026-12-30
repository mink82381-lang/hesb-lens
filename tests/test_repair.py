"""Corrections from comparing readings, first seen on a faint receipt photographed sideways. Shop and house number are invented."""
from conftest import lines

from hesb_lens import repair
from hesb_lens.short_forms import listed
from hesb_lens.understand import invented

FIRST = lines("RESTORAN NASI KANDAR CONTOH", "NO 1B-A TAMAN ENGGANG", "JALAN LANGGAR 05160", "ALOR SETAR KEDADALILAMAN", "Tosai Teltr 5.20 1 3.20 SR", "Teh Ais 2.50 2.50 SR")
SECOND = lines("RESTORAN NASI KANDAR CONTOH", "NO 1BA TAMAN ENG GANG", "JALAN LANGGAR 05460", "ALOR SETAR KEDARDALUILAMAN", "Fosai Telur 5.20 1 3.20 SR", "Teh Ais 2.50 1 250 SR")


def test_item_names_are_compared_with_the_printed_row_and_the_word_list():
    assert repair.item_name("Tech Air", "2.50", [FIRST, SECOND]) == ("Teh Ais", True)
    assert repair.item_name("Tosoi Telur", "3.20", [FIRST, SECOND]) == ("Tosai Telur", True)
    # Nothing printed supports a listed word, so nothing is changed.
    assert repair.item_name("Tosoi Telur", "2.50", [FIRST, SECOND]) == ("", False)
    assert repair.item_name("Teh Ais", "2.50", [FIRST, SECOND]) == ("", False)
    assert repair.item_name("GLUE STICK", "9.00", [lines("GLUE STICK 9.00"), []]) == ("", False)
    # Close to a listed word in both readings, but printed differently in both: changed, not proven.
    assert repair.item_name("Tosoi", "3.20", [lines("Fosai 3.20"), []]) == ("Tosai", False)


def test_address_words_need_both_readings_and_digits_are_left_alone():
    fixed = repair.text("NO 18-A, TAMAN ENGSANG JALAN LANGGAR 06540 AJOR SETAR", FIRST, SECOND)
    assert fixed == "NO 18-A, TAMAN ENGGANG JALAN LANGGAR 06540 ALOR SETAR"
    assert repair.text("TAMAN ENGSANG", FIRST, lines("TAMAN BUNGA")) == "TAMAN ENGSANG"
    assert repair.text("Jalan Dango", lines("Jalan Denga"), lines("Jalan Denga")) == "Jalan Dango"  # Denga is no known word
    same = "Ground Floor, Jalan Pinang"
    assert repair.text(same, lines("Grounb Floor Jalan Pinang"), lines("Grounb Floor Jalan Pinang")) == same


def test_english_names_come_from_the_list_or_stay_empty():
    assert listed("Tosai Telur") == "Egg thosai" and listed("TEH O AIS") == "Iced tea without milk"
    assert listed("BERAS WANGI 5KG") == "Fragrant rice 5KG" and listed("BERAS JATI 5KG") == ""
    assert listed("LANTAI") == ""
    assert invented("Tosoi Telur", "Fried Egg Rice (Nasi Goreng Telur)")
    assert not invented("Ayam Goreng", "Fried chicken") and not invented("COCA COLA", "Coca Cola")
