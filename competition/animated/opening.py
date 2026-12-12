# ruff: noqa: E501, RUF001
"""Introduce the research question with one record in a music shop."""

from __future__ import annotations

from typing import TYPE_CHECKING

from deck import CORAL, GREEN, INK, LINE, MUTED, WHITE

if TYPE_CHECKING:
    from deck import Deck


def cover(deck: Deck) -> None:
    slide = deck.slide("EraSeMap")
    slide.circle(88, 67, 17, GREEN)
    slide.circle(111, 82, 9, CORAL)
    slide.text(89, 131, 764, 157, "EraSeMap", size=83, bold=True)
    slide.text(
        92, 299, 890, 112,
        "Проверка удаления\nперсональных данных",
        size=33, color=CORAL, bold=True,
    )
    slide.text(94, 432, 814, 159,
               "Оператор загружает архив в отдельную базу и проверяет, вернулись ли удалённые записи.",
               23, INK)
    s = slide
    archive = s.group(
        s.rect(961, 225, 316, 165, WHITE, LINE, radius=12),
        s.text(986, 239, 252, 45, "Архив магазина", 19, MUTED, True),
        s.rect(993, 299, 244, 58, "#F4E9DC", CORAL, radius=7),
        s.text(1009, 308, 212, 42, "Счёт № 100", 19, CORAL, True), name="Архив со счётом")
    s.show(archive, at=.12, duration=.37)
    s.line(1115, 393, 1115, 476, GREEN, 3)
    s.line(1106, 466, 1115, 477, GREEN, 3)
    s.line(1124, 466, 1115, 477, GREEN, 3)
    token = s.circle(1108,448,14,GREEN)
    s.show(token,at=.51,duration=.01,effect="appear")
    s.move(token,0,50,at=.51,duration=.51)
    status = s.group(
        s.rect(925, 489, 388, 103, "#E6EDE4", GREEN, radius=12),
        s.text(950, 500, 337, 38, "Проба с журналом", 17, MUTED),
        s.text(950, 540, 340, 43, "Счёт не вернулся", 19, GREEN, True),
        name="Проверенный результат для счёта 100")
    s.show(status, at=1.09, duration=.43)
    slide.text(94, 656, 950, 42, "Нұрланұлы Дулат  ·  9 «Б»  ·  Алматы, 2026", size=20, color=GREEN, bold=True)
    slide.text(94, 706, 1150, 36, "Білім-инновация  ·  Руководитель Смағұл Ерзат Айдынұлы", size=15, color=MUTED)
    slide.note(
        "В этом докладе я показываю одну операторскую задачу: до возвращения магазина в работу проверить пробное восстановление копии с журналом удалений. В отчёте по учебному магазину Chinook ни один из 77 удалённых счетов не вернулся, а остальные 335 совпали с исходными данными в каждом из трёх хранилищ. Это результат локального опыта EraSeMap на опубликованной учебной базе. Я Нұрланұлы Дулат, 9 «Б», Алматы, 2026. Руководитель — Смағұл Ерзат Айдынұлы."
    )


def timeline(deck: Deck) -> None:
    slide = deck.slide("Почему запись возвращается")
    slide.text(96, 81, 1250, 92, "Как архив возвращает счёт № 100", size=43, bold=True)
    slide.text(97, 165, 1250, 50, "Разберём один путь возврата — загрузку копии, созданной до удаления.", 20, MUTED)
    slide.text(96, 218, 205, 43, "Время", size=20, color=MUTED)
    slide.line(341, 242, 1337, 242, LINE)
    slide.line(1326, 234, 1337, 242, MUTED)
    slide.line(1326, 250, 1337, 242, MUTED)
    for x, stage in ((364, "Сохранили копию"), (694, "Удалили счёт"), (1024, "Загрузили копию")):
        slide.circle(x - 6, 236, 12, GREEN)
        slide.text(x, 266, 315, 49, stage, size=20, color=INK, bold=True)

    slide.rect(96, 333, 1248, 134, WHITE, LINE, radius=15)
    slide.rect(96, 496, 1248, 134, WHITE, LINE, radius=15)
    slide.text(117, 378, 219, 50, "Рабочая база", size=20, bold=True)
    slide.text(117, 541, 215, 50, "Архивная копия", size=20, bold=True)
    for x in (342, 618, 991):
        slide.line(x, 349, x, 451, LINE)
        slide.line(x, 512, x, 614, LINE)

    saved = slide.group(
        slide.rect(363, 369, 214, 58, CORAL, radius=10),
        slide.text(374, 377, 195, 43, "Счёт № 100", size=19, color=WHITE, bold=True),
        slide.rect(363, 532, 214, 58, CORAL, radius=10),
        slide.text(374, 540, 195, 43, "Счёт № 100", size=19, color=WHITE, bold=True),
        name="Счёт 100 есть в базе и сохранённой копии",
    )
    deleted = slide.group(
        slide.rect(693, 369, 214, 58, WHITE, GREEN, radius=10),
        slide.text(704, 377, 195, 43, "Счёта нет", size=18, color=GREEN, bold=True),
        slide.rect(693, 532, 214, 58, CORAL, radius=10),
        slide.text(704, 540, 195, 43, "Счёт № 100", size=19, color=WHITE, bold=True),
        name="Удалили строку из базы, но не из копии",
    )
    route = slide.group(
        slide.line(925, 560, 1033, 396, CORAL, 3),
        slide.line(1021, 402, 1033, 396, CORAL, 3),
        slide.line(1033, 396, 1032, 410, CORAL, 3),
        name="Восстановление переносит счёт из копии",
    )
    returned = slide.group(
        slide.rect(1045, 369, 268, 58, CORAL, radius=10),
        slide.text(1057, 377, 242, 43, "Счёт вернулся", size=18, color=WHITE, bold=True),
        name="Счёт 100 снова в рабочей базе",
    )
    kept = slide.group(
        slide.rect(1045, 532, 268, 58, "#F4E9DC", CORAL, radius=10),
        slide.text(1060, 542, 238, 41, "Счёт остался", 18, CORAL, True),
        name="Счёт остаётся в старом архиве")
    slide.show(kept, at=.86, duration=.30)
    marker = slide.circle(1025, 388, 16, CORAL)
    slide.show(saved, at=0.02, duration=0.30)
    slide.show(deleted, at=0.48, duration=0.36)
    slide.show(route, at=0.93, duration=0.26)
    slide.show(marker, at=1.03, duration=0.05, effect="appear")
    slide.move(marker, 108, -164, at=1.03, duration=0.77)
    slide.show(returned, at=1.85, duration=0.34)
    slide.text(96, 665, 1248, 61, "Счёт появился в рабочей базе. Его экземпляр в архиве тоже сохранился.", size=22, color=INK, bold=True)
    slide.note(
        "Счёт № 100 — постоянный пример для объяснения пути. Он есть в архивной копии на момент её создания. После удаления из рабочей базы строка остаётся в архиве; загрузка старой копии возвращает её. Значок счёта намеренно остаётся в архивной ячейке на всём протяжении схемы: удаление из текущей базы не меняет уже сохранённую копию. В отдельном учебном примере проекта рассматривались пять ветвей данных; здесь показана только ветвь архивного восстановления. В опыте Chinook проверялись счета, а не биометрические шаблоны или обучение модели."
    )


def rehearsal(deck: Deck) -> None:
    slide = deck.slide("Репетиция восстановления")
    slide.text(92, 65, 1260, 84, "Как поставили опыт с архивом?", 42, bold=True)
    slide.text(94, 156, 1248, 82, "Один архив учебного магазина Chinook восстановили двумя способами. В журнале были перечислены покупатели, чьи счета уже удалили.", 21, MUTED)
    slide.text(94, 272, 355, 64, "Способ", 20, MUTED, True)
    slide.text(481, 272, 402, 64, "После загрузки архива", 20, INK, True)
    slide.text(924, 272, 419, 64, "Повтор загрузки снимка", 20, INK, True)
    for y in (341, 455, 570):
        slide.line(92,y,1345,y,LINE,2)
    for x in (451,897):
        slide.line(x,291,x,570,LINE,1)
    for j,(label,first,second,col) in enumerate((
            ("Без журнала","Проверили счета","Не проводили",CORAL),
            ("С журналом","Проверили счета","Проверили ещё раз",GREEN))):
        y=367+j*115
        labelid=slide.text(94,y,342,59,label,23,col,True)
        firstid=slide.text(481,y,385,59,first,21,INK)
        secondid=slide.text(924,y,420,59,second,21,GREEN if j else MUTED,j==1)
        slide.show(labelid,at=.1+.60*j,duration=.32)
        slide.show(firstid,at=.30+.60*j,duration=.32)
        slide.show(secondid,at=.51+.60*j,duration=.36)
    bottom=slide.text(95,644,1240,84,"Сверяли две группы: счета выбранных покупателей и счета, которые должны сохраниться.",22,INK,True)
    slide.show(bottom,at=1.72,duration=.37)
    slide.note(
        "Репетиция выполнена на опубликованной учебной базе музыкального магазина Chinook. Единица подсчёта — счёт. Обычное восстановление сразу вернуло 77 целевых счетов. Вариант с журналом удалений сразу оставил ноль целевых счетов; после повтора операций целевые счета также не появились. В каждом из трёх управляемых хранилищ сверка подтвердила совпадение 335 остальных счетов с исходником. Это два наблюдения после восстановления и дополнительное наблюдение после повтора для защищённого варианта. Данные продаж в Chinook учебные; опыт локальный."
    )
