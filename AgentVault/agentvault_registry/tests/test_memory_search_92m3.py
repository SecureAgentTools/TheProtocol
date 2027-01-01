"""V0692 92-M3: how the memory's search splits words and ranks, without a database (services/memory_search)."""
from __future__ import annotations

from collections import Counter

import pytest
from pydantic import ValidationError

from agentvault_registry.services import memory_search as ms


def test_a_name_is_kept_whole_and_in_its_parts_and_endings_stay():
    assert ms.words("See price_list.py") == ["see", "price_list.py", "price", "list", "py"]
    assert ms.words("theprotocol_getAgentToken") == ["theprotocol_getagenttoken", "theprotocol", "getagenttoken", "get", "agent", "token"]
    assert ms.words("Suppliers SUPPLIER Lieferant") == ["suppliers", "supplier", "lieferant"]
    assert ms.words("a-b/c, 3.14!") == ["a-b/c", "a", "b", "c", "3.14", "3", "14"]
    assert ms.words("") == [] and ms.words(None) == []


def test_only_a_script_without_spaces_is_cut_into_pairs():
    assert ms.words("价目表 改了") == ["价目", "目表", "改了"]
    assert ms.words("表") == ["表"]
    assert ms.words("Preis价目list") == ["preis", "价目", "list"]
    assert ms.words("Preisliste") == ["preisliste"]                   # no language is assumed: nothing is taken apart


def test_a_word_longer_than_the_table_takes_is_cut_the_same_way_in_the_entry_and_in_the_question():
    long = "x" * 200
    assert ms.words(long) == ["x" * ms.WORD_MOST]
    assert set(ms.counted(None, long)) == set(ms.words(long))


def test_the_title_counts_twice():
    got = ms.counted("Price list", "The price list changes on Mondays.")
    assert got["price"] == 3 and got["changes"] == 1 and got["list"] == 3


def test_a_word_in_half_of_all_entries_counts_not_at_all_once_there_are_more_than_thirty():
    df = {"the": 20, "price": 3, "zebra": 1, "gone": 0}
    assert ms.rare(df, 40) == ["zebra", "price"]                     # half of 40 is 20: left out; a word of none says nothing
    assert ms.rare(df, 41) == ["zebra", "price", "the"]
    assert ms.rare(df, ms.HALF_FROM) == ["zebra", "price", "the"]    # a small memory keeps every word
    assert ms.rare(df, 40, most=1) == ["zebra"]
    assert ms.rare({"the": 4, "price": 1}, 7, telling=True) == ["price"]   # said of the brief: "the" tells nothing, however small


def test_a_rare_word_weighs_more_and_a_long_entry_has_no_advantage():
    df = {"rare": 1, "usual": 10}
    rows = [(1, "usual", 1, 10), (2, "rare", 1, 10)]
    assert [e for e, _s in ms.rank(df, rows, 40, 10)] == [2, 1]
    rows = [(1, "rare", 1, 200), (2, "rare", 1, 8)]
    assert [e for e, _s in ms.rank({"rare": 2}, rows, 40, 10)] == [2, 1]
    rows = [(1, "rare", 1, 10), (2, "rare", 1, 10)]
    assert [e for e, _s in ms.rank({"rare": 2}, rows, 40, 10)] == [2, 1]      # alike: the newer entry first


def test_twelve_sentences_of_a_script_without_spaces_are_found():
    zh = [("供应商每周一更改价目表", "价目表什么时候更改"), ("第五章的图片还没有订购", "哪一章的图片没有订购"),
          ("每个价格都要写明日期和来源", "价格需要写来源吗"), ("仓库在星期五下午关门", "仓库星期五几点关门"),
          ("翻译由研究员负责检查", "谁负责检查翻译"), ("客户希望目录用蓝色封面", "目录的封面用什么颜色"),
          ("发票必须在十天之内付款", "发票多久之内要付款"), ("打印机只接受横向页面", "打印机接受哪种页面"),
          ("会议改到上午九点开始", "会议上午几点开始"), ("旧的图片保存在档案室", "旧图片保存在哪里"),
          ("运费从一月起按重量计算", "运费按什么计算"), ("索引由家务助手每天更新", "索引多久更新一次")]
    counts = {i: ms.counted(None, sentence) for i, (sentence, _q) in enumerate(zh)}
    df = Counter(w for c in counts.values() for w in c)
    mean = sum(sum(c.values()) for c in counts.values()) / len(counts)
    for i, (_sentence, question) in enumerate(zh):
        said = ms.rare({w: df[w] for w in ms.words(question)}, len(counts))
        rows = [(e, w, c[w], sum(c.values())) for e, c in counts.items() for w in said if w in c]
        assert ms.rank(df, rows, len(counts), mean)[0][0] == i, question


def test_one_list_stays_as_it_is_and_several_become_one_by_their_places():
    one = [(7, 3.0), (5, 2.0), (9, 1.0)]
    assert ms.joined([one]) == [7, 5, 9]
    assert ms.joined([]) == [] and ms.joined([[], []]) == []
    # 3 stands in both lists; then the two first and second places, a tie of 2 and 4 by the better score
    assert ms.joined([[(1, 9.0), (2, 8.0), (3, 7.0)], [(3, 1.0), (4, 0.5)]]) == [3, 1, 2, 4]
    # two second places weigh more than one first place
    assert ms.joined([[(1, 9.0), (3, 2.0)], [(2, 5.0), (3, 1.0)]]) == [3, 1, 2]


def test_the_tool_asks_for_several_ways_and_takes_as_many_as_the_route():
    from agentvault_registry.mcp.tools_memory import MEMORY_TOOL_SCHEMAS
    from agentvault_registry.routers.memory import SearchIn
    tool = next(s for s in MEMORY_TOOL_SCHEMAS if s["name"] == "theprotocol_searchMemory")
    words = tool["inputSchema"]["properties"]["words"]
    assert "three to six ways" in tool["description"]
    assert (words["type"], words["minItems"], words["maxItems"], words["items"]["maxLength"]) == ("array", 1, ms.WAYS_MOST, 500)
    assert SearchIn(words=["a"] * ms.WAYS_MOST).limit == SearchIn(words="a").limit == ms.SHOWN_MOST == 20
    for bad in ([], ["a"] * (ms.WAYS_MOST + 1), ["a", ""], ["x" * 501], "", 3):
        with pytest.raises(ValidationError):
            SearchIn(words=bad)
