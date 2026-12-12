# ruff: noqa: E501, RUF001
"""Measured recovery outcomes for the Russian defense."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from deck import CORAL, GREEN, INK, LINE, MUTED
from native_chart import insert_invoice_chart

if TYPE_CHECKING:
    from deck import Deck


def invoices(deck: Deck, case: dict) -> None:
    s = deck.slide("Возврат счетов Chinook")
    total = int(case["total_invoices"])
    selected = int(case["target_customers"])
    target = int(case["target_invoices"])
    ordinary = int(case["ordinary_returned"])
    guarded = int(case["guarded_returned"])
    assert ordinary == target == 77 and guarded == 0 and total == 412 and selected == 11
    s.text(86, 68, 1280, 82, "Что вернулось из архива?", 43, bold=True)
    s.text(
        88,
        155,
        1260,
        66,
        f"В магазине {total} счетов. Выбрали {selected} покупателей с номерами, кратными пяти. Удалили все их счета.",
        23,
        MUTED,
    )
    chart = insert_invoice_chart(s, case, 68, 252, 890, 365)
    s.show(chart, at=0.18, duration=0.82, effect="wipe")
    s.line(985, 265, 985, 594, LINE, 2)
    ordinary_count = s.text(1021, 274, 326, 76, f"{ordinary} из {target}", 34, CORAL, True)
    s.show(ordinary_count, at=0.72, duration=0.36)
    ordinary_label = s.text(1023, 340, 322, 77, "вернулись без\nжурнала удалений", 21, MUTED)
    s.show(ordinary_label, at=0.96, duration=0.34)
    guarded_count = s.text(1021, 437, 326, 76, f"{guarded} из {target}", 34, GREEN, True)
    s.show(guarded_count, at=1.24, duration=0.36)
    guarded_label = s.text(1023, 503, 322, 76, "вернулись после\nприменения журнала", 21, MUTED)
    s.show(guarded_label, at=1.48, duration=0.34)
    s.line(88, 642, 1344, 642, LINE)
    s.text(90, 663, 1250, 55, "Каждый счёт учитывали один раз, даже если его копии были в трёх хранилищах.", 20, INK, True)
    s.note(
        "В опыте использовали опубликованную учебную базу Chinook с вымышленными покупателями и продажами. Из 412 счетов выбрали счета 11 клиентов, у которых ID кратен пяти, и удалили их. Без журнала вернулись все 77 выбранных счетов, при восстановлении с журналом и повторе операций — ни одного. Это локальный опыт на данных таблицы Invoice."
    )


def preservation(deck: Deck, case: dict) -> None:
    s = deck.slide("Проверка счетов двух покупателей")
    s.text(88, 69, 1270, 87, "Какие счета вернулись из архива?", 42, bold=True)
    s.text(90, 163, 1260, 72, "В опыте удаляли счета покупателя № 5. Счета покупателя № 2 должны были сохраниться.", 22, MUTED)
    customer = 5
    ids = case["target_invoice_ids_by_customer"][str(customer)]
    assert len(ids) == 7 and 100 in ids and case["guarded_returned"] == 0
    also = ", ".join(str(i) for i in ids if i != 100)
    s.line(88, 251, 1347, 251, LINE, 2)
    s.line(585, 276, 585, 592, LINE, 2)
    s.text(91, 282, 462, 48, "Удалённый счёт № 100", 24, INK, True)
    for y, label, result, color, at in (
        (367, "Без журнала", "Найден", CORAL, .20),
        (427, "С журналом", "Отсутствует", GREEN, .68),
    ):
        r = s.group(s.text(94,y,222,56,label,20,MUTED),
                    s.text(304,y,256,56,result,21,color,True),name=label)
        s.show(r, at=at, duration=.34)
    rest=s.text(94, 517, 462, 79, "Так же проверены ещё шесть счетов:\n" + also + ".", 17,MUTED)
    s.show(rest, at=1.1, duration=.30)
    row = case["retained_example"]
    fields = [f"№ {row['customer']}",f"№ {row['invoice']}",
              date.fromisoformat(row["date"]).strftime("%d.%m.%Y"),row["total"].replace(".",",")]
    s.text(622,282,725,54,"Сохранённый счёт № 1",24,INK,True)
    cols = [(802,134),(944,70),(1020,167),(1192,148)]
    for (x,w),name in zip(cols,["Владелец","Счёт","Дата","Сумма"],strict=True):
        s.text(x,364,w,43,name,16,MUTED,True)
    for j,(label,color) in enumerate((("В источнике",INK),("После",GREEN))):
        y=423+70*j
        s.line(620,y-13,1348,y-13,LINE,1)
        cells=[s.text(622,y,174,53,label,16,MUTED,True)]
        for (x,w),value in zip(cols,fields,strict=True):
            cells.append(s.text(x,y,w,56,value,19,color,True))
        s.show(s.group(*cells,name=label),at=1.18+.40*j,duration=.34)
    exact, expected = case["retained_exact"], case["retained_expected"]
    assert exact == expected == 335 and len(case["operator_rehearsal"]["stores"]) == 3
    s.line(88,626,1348,626,LINE,2)
    result=s.text(90,651,1258,88,
                  f"У {exact} из {expected} сохранённых счетов все четыре поля совпали с источником "
                  "в каждом из трёх хранилищ.",22,GREEN,True)
    s.show(result,at=2.03,duration=.37)
    s.note("Слева — удалённые счета одного покупателя. В старой копии нашли каждый из семи. "
           "В варианте с журналом после восстановления и загрузки снимка отсутствовали все семь. "
           "Справа — один сохранённый счёт другого покупателя. Вся сверка по исходной таблице "
           "Invoice охватила номер покупателя, номер счёта, дату и сумму. По всем 335 оставшимся "
           "счетам эти значения совпали в основной таблице, копии для чтения и снимке.")


def closing(deck: Deck, case: dict) -> None:
    s = deck.slide("Решение оператора")
    report = case["operator_rehearsal"]
    target, returned = case["target_invoices"], case["guarded_returned"]
    exact, expected = case["retained_exact"], case["retained_expected"]
    assert report["verdict"] == "PASS" and all(
        v["guarded_target_rows"] == returned == 0 and v["retained_exact"] == exact
        for v in report["stores"].values())
    s.text(88,69,1270,87,"Решение для архива Chinook",42,bold=True)
    s.text(90,166,1248,73,"Для проверенной копии Chinook оператор может выбрать восстановление с текущим журналом удалений.",23,MUTED)
    s.rect(88,284,1259,312,"#E6EDE4",LINE,radius=15)
    s.line(714,319,714,559,"#B1C4B8",2)
    for x,value,label,at in (
        (131,f"{returned} из {target}","удалённых счетов вернулись\nпосле загрузки снимка",.38),
        (765,f"{exact} из {expected}","сохранённых счетов совпали\nс исходными по четырём полям",.87),
    ):
        metric=s.group(s.text(x,324,538,119,value,59,GREEN,True),
                       s.text(x+3,462,525,85,label,22,INK),name=label.splitlines()[0])
        s.show(metric,at=at,duration=.41)
    line=s.line(91,646,1346,646,LINE,2)
    s.show(line,at=1.39,duration=.36,effect="wipe")
    action=s.text(91,669,1260,73,"При смене архива или журнала оператор повторяет пробное восстановление.",22,INK,True)
    s.show(action,at=1.76,duration=.38)
    s.note("Решение относится к конкретному учебному архиву и текущему журналу удалений "
           "в момент опыта. В отдельной рабочей области загрузили архив, применили журнал, "
           "повторили загрузку управляемого снимка и проверили три места хранения. "
           "Заново провести пробу нужно при изменении архива, журнала или набора операций. "
           "Для других способов восстановления требуются отдельные проверки.")
