"""A seller or address can be almost the same as the print and still be wrong (seen on real photos, 25 December 2026)."""
from conftest import lines

from hesb_lens import evidence, strict


def doubt(field, value, page, second=()):
    found = evidence.check_text(value, page, 3 if field == "seller" else 7)
    assert found.status == evidence.VERIFIED  # the older check alone accepts it
    return strict.doubt(field, value, page, found.lines, lambda: list(second))


def test_the_whole_printed_name_is_wanted():
    assert doubt("seller", "PETRONAS ABU", lines("STESEN MINYAK PETRONAS ABU", "Lot 5, Jalan Satu"))[1] == "STESEN MINYAK PETRONAS ABU"
    assert doubt("seller", "GOLDEN RIB HOUSE", lines("RESTAURANT", "GOLDEN RIB HOUSE", "12, Jalan Satu"))[1] == "RESTAURANT GOLDEN RIB HOUSE"
    assert doubt("seller", "MAJU MART SDN BHD", lines("MAJU MART SDN BHD", "(JALAN LAMA)", "12, Jalan Satu"))[1] == "MAJU MART SDN BHD (JALAN LAMA)"
    assert doubt("seller", "Aman Jaya Enterprise PS Taman Baru", lines("Aman Jaya Enterprise", "PS Taman Baru", "Lot 7"))[1] == "Aman Jaya Enterprise"

    assert doubt("seller", "PETRONAS STESEN MINYAK PETRONAS ABU", lines("PETRONAS", "STESEN MINYAK PETRONAS ABU", "Lot 5"))[1] == "STESEN MINYAK PETRONAS ABU"
    assert doubt("seller", "AB PHARMACY MAJU HEALTH SDN BHD", lines("AB PHARMACY", "MAJU HEALTH SDN BHD", "Lot 5"))[1] == "MAJU HEALTH SDN BHD"


def test_right_names_stay_verified():
    for name, page in (("URBAN IDEA SDN BHD", lines("URBAN 1DEA SDN BHD (417940-M),")), ("SEVEN MART S/B", lines("SEVEN MART S/B (519537-X)")),
                       ("AEON CO. (M) BHD", lines("AEON CO. (M) BHD (126926-H)")), ("BANH MI CAFE SDN BHD", lines("Dimiliki: banh mi cafe sdn bhd 1110644-W")),
                       ("HOME BUILDER HARDWARE & ELECTRICAL", lines("HOME BUILDER HARDWARE &", "ELECTRICAL", "NO 5")),
                       ("MAJU MART SDN BHD", lines("MAJU MART", "SDN BHD", "12, Jalan Satu")), ("MAJU MART SDN BHD", lines("MAJU MART SDN BHD", "(COPY OF RECEIPT)", "12, Jalan Satu")), ("MAJU TENAGA SDN BHD", lines("MAJU TENAGA SDN BHD (BILL)"))):
        assert doubt("seller", name, page) == ("", ""), name


def test_a_wrong_letter_is_not_verified():
    page = lines("BANDAR TUN RAZAK", "Lot 5, Jalan Satu")
    assert doubt("seller", "PANDAR TUN RAZAK", page) == ('The word "PANDAR" is not printed like that.', "BANDAR TUN RAZAK")
    # The second reading of the picture may settle it, and nothing is made up when no known word is near.
    faint = lines("GUARDIAN HEALTH SDN BHD".replace("G", "b", 1))
    assert doubt("seller", "GUARDIAN HEALTH SDN BHD", faint, lines("GUARDIAN HEALTH SDN BHD")) == ("", "")
    assert doubt("seller", "GUARDIAN HEALTH SDN BHD", faint)[1] == ""


def test_addresses_start_at_the_address_and_keep_the_postcode():
    page = lines("PSS TMN MAWAR 1", "4A, JLN SATU", "TMN MAWAR, SKUDAI, JOHOR", "07-5214921")
    assert doubt("address", "PSS TMN MAWAR 1, 4A, JLN SATU, TMN MAWAR, SKUDAI, JOHOR", page)[1] == "4A, JLN SATU, TMN MAWAR, SKUDAI, JOHOR"
    assert doubt("address", "4A, JLN SATU, TMN MAWAR, SKUDAI, JOHOR", page) == ("", "")
    page = lines("LOT 21 JLN SATU", "SETIU TERENGGANU", "22100 tel: (609) 609-8600")
    assert doubt("address", "LOT 21 JLN SATU SETIU TERENGGANU", page)[1] == "LOT 21 JLN SATU SETIU TERENGGANU 22100"
    page = lines("LOT 21 JLN SATU", "SETIU TERENGGANU", "GST NO: 22100")
    assert doubt("address", "LOT 21 JLN SATU SETIU TERENGGANU", page) == ("", "")
    page = lines("Jaian Lapangan Terbang", "47200 SUBANG SELANGOR")
    assert doubt("address", "JALAN LAPANGAN TERBANG 47200 SUBANG SELANGOR", page) == ("", "")


def test_a_shop_name_above_the_company_is_only_mentioned():
    page = lines("CONTOH STATIONERY SHOP", "NO. 3, JALAN SATU", "Owned By :", "CONTOH SUPPLY SDN BHD")
    assert strict.other_name("CONTOH SUPPLY SDN BHD", page, (3,)) == "CONTOH STATIONERY SHOP"
    assert strict.other_name("CONTOH STATIONERY SHOP", page, (0,)) == ""


def test_a_brand_and_its_company_are_not_one_name():
    page = lines("OLD TOWN WHITE COFFE", "Old Town Kopitiam Sdn Bhd", "Lot 5, Jalan Contoh")
    why, better = strict.doubt("seller", "OLD TOWN WHITE COFFE Old Town Kopitiam Sdn Bhd", page, (0, 1), lambda: page)
    assert "joined" in why and better == "Old Town Kopitiam Sdn Bhd"
    page = lines("SYARIKAT PERNIAGAAN GIN KEE", "SDN BHD", "NO 5 JALAN A")
    assert strict.doubt("seller", "SYARIKAT PERNIAGAAN GIN KEE SDN BHD", page, (0, 1), lambda: page) == ("", "")


def test_a_fuel_brand_alone_gives_way_to_the_name_of_the_station():
    from conftest import lines
    page = lines("PETRONAS", "STESEN MINYAK PETRONAS ABIE", "PS Taman Universiti 1", "Lot PTD 44992, Jalan Pendidikan")
    assert strict.station("PETRONAS", page) == "STESEN MINYAK PETRONAS ABIE"
    page = lines("PETRONAS", "Roshan Jaan Enterprise", "PS Taman Sri Sentosa", "Lot 737, Taman Sri Sentosa")
    assert strict.station("PETRONAS Roshan Jaan Enterprise", page) == strict.station("PETRONAS", page) == "Roshan Jaan Enterprise"
    assert strict.station("PETRONAS", lines("PETRONAS", "PS TAMAN MAJU", "CASHIER: ALI")) == "PETRONAS"
    assert strict.station("SHELLFISH HOUSE SDN BHD", page) == "SHELLFISH HOUSE SDN BHD"
