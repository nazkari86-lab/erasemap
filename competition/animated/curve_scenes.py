# ruff: noqa: E501, RUF001
"""Two editable plots: a controlled replay and matched pairs on a local benchmark."""
from __future__ import annotations

from math import ceil
from statistics import median

from deck import CORAL, GREEN, INK, LINE, MUTED, Deck
from line_chart import insert_line_chart


def _decimal(number):
    return f"{number:.1f}".replace(".", ",")


def replay_curve(deck: Deck, data: dict) -> None:
    slide = deck.slide("Возврат записей при повторных обращениях")
    slide.text(88, 63, 1260, 85, "Когда записи вернулись в базу?", 42, bold=True)
    slide.text(90, 157, 1260, 88,
               "Взяли порядок обращений из трассы Twitter. В нашей модели PostgreSQL чтение могло "
               "заново записать строку. Выбрали 32 ключа, к которым обращались повторно.", 21, MUTED)
    points = data["checkpoints"]
    assert points == list(range(0, 15001, 1250))
    total = data["targets"]
    sweep = data["restore_sweep"]
    first_full = sweep.index(total)
    assert max(data["guarded"]) == 0 and all(n == total for n in data["native"])
    slide.text(91, 269, 1170, 41, "Вернувшиеся записи из 32 выбранных", 17, MUTED, True)
    chart = insert_line_chart(
        slide, name="RecoveryCurve", categories=[f"{n / 1000:g}".replace(".", ",") for n in points],
        series=[("Обычный архив", data["native"]), ("Разовая очистка", sweep),
                ("Журнал EraSeMap", data["guarded"])],
        value_labels={1: {1, first_full}, 2: {len(points)-1}},
        y_min=0, y_max=40, y_step=8, x=78, y=317, w=1280, h=294,
    )
    slide.show(chart, at=.12, duration=1.18, effect="wipe")
    slide.text(91, 615, 880, 40, "Повторено обращений, тыс.", 16, MUTED)
    slide.line(90, 656, 1347, 656, LINE)
    a = slide.text(90, 674, 710, 78, f"После разовой очистки вернулись {sweep[1]} из {total}\nк 1 250 обращениям и все {total} к 11 250.", 19, CORAL, True)
    b = slide.text(846, 674, 496, 76, f"С журналом — 0 из {total}\nна всех {len(points)} замерах.", 19, GREEN, True)
    slide.show(a, at=1.42, duration=.39)
    slide.show(b, at=1.90, duration=.39)
    slide.note(
        "Это локальный опыт на PostgreSQL с искусственными значениями. Из внешней трассы использовали "
        "порядок обращений. Она не сообщает результат чтения. В модели обращение, кроме удаления, "
        "могло материализовать старое значение. Предпочтение при отборе отдавали ключам, которые повторно "
        "встретились и могли вернуться. Все 32 выбранных ключа отвечали этому условию. По этому опыту "
        "нельзя оценить вероятность возврата произвольной записи. Для трёх вариантов брали один архив. "
        "Счётчики и контрольные отпечатки сохранённых записей проверяли после каждых 1 250 обращений. "
        "На 11 250 впервые измерено 32 для разовой очистки. Момент между замерами не определяли."
    )


def paired_curve(deck: Deck, raw: dict) -> None:
    slide = deck.slide("Парное сравнение времени обработки")
    records = raw["holdout_records"]
    modes = ("rebuild_all", "targeted_exact_cdc")
    groups = {mode: sorted((r for r in records if r["strategy"] == mode), key=lambda r:r["seed"])
              for mode in modes}
    pairs = list(zip(groups[modes[0]], groups[modes[1]], strict=True))
    assert len(pairs) == 20 and len({a["seed"] for a, _ in pairs}) == len(pairs)
    assert all(a["seed"] == b["seed"] and a["seconds"] > b["seconds"] for a,b in pairs)
    assert all(r["retained_count"] == r["expected_retained_count"] == 249 for r in records)
    series = [(f"Пара {i}", [round(a["seconds"]*1000,3), round(b["seconds"]*1000,3)])
              for i,(a,b) in enumerate(pairs,1)]
    first, second = zip(*(values for _,values in series), strict=True)
    result = raw["summary"]
    slide.text(88, 63, 1270, 86, "Сколько времени занимает обработка?", 42, bold=True)
    slide.text(90,156,1260,88, "Замер начинали после удаления записи в основной базе. В каждой из 20 пар "
               "два способа обрабатывали один и тот же набор данных на локальном стенде.", 21, MUTED)
    slide.text(90, 259, 825, 46, "Время обработки, мс", 17, MUTED, True)
    chart = insert_line_chart(
        slide, name="PairedTiming", categories=["Полная перестройка","Точечное удаление"],
        series=series, paired=True, y_min=0, y_max=50*ceil(max(first)/50), y_step=50,
        x=78,y=306,w=798,h=332,
    )
    slide.show(chart, at=.16, duration=1.04, effect="wipe")
    slide.line(905, 272, 905, 634, LINE, 2)
    for y, label, value, at in (
        (286, "Точечная обработка быстрее", "в " + _decimal(result["paired_speedup"]["geometric_mean"]) + " раза", 1.1),
        (452, "Сокращение объёма записи", _decimal(100*result["bytes_reduction"]) + "%", 1.45),
    ):
        result_group = slide.group(slide.text(942,y,409,48,label,17,MUTED),
                                   slide.text(938,y+46,415,83,value,37,GREEN,True),name=label)
        slide.show(result_group, at=at, duration=.36)
    slide.line(90, 657, 1347, 657, LINE)
    label = slide.text(90,676,1260,73,
                       f"Каждая линия — один опыт. Медианы — {_decimal(median(first))} мс и {_decimal(median(second))} мс.", 21, INK,True)
    slide.show(label, at=1.92, duration=.36)
    slide.note(
        "Один отрезок соединяет два результата одного опыта. Каждая пара начинала с одинакового "
        "состояния после удаления исходной строки. Порядок запуска способов чередовали. "
        "Геометрическое среднее парных отношений составило 17,64; 95-процентный интервал повторной "
        "выборки по парам — 16,39–18,98. Это отдельная статистика от отношения двух медиан. "
        "Измерение объёма учитывало данные, записанные приложением, и файлы: 12 849 080 байтов при полной "
        "перестройке и 691 780 при точечном удалении. Физическую запись на диск и сетевой трафик "
        "не измеряли. В каждом опыте оба варианта сохранили 249 остальных записей."
    )
