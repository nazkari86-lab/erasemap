"""Build a self-contained Russian report with counts recomputed from the predictions."""

import argparse
import json
from collections import Counter

from scripts.audit_bank77 import REPORTS, ROOT, SEEDS, main, metrics, require
from scripts.verify77 import fixed_report, load

# ruff: noqa: RUF001
TITLES = """Возврат денег не отображается
Активация карты
Возрастные ограничения
Apple Pay или Google Pay
Поддерживаемые банкоматы
Автопополнение
Баланс после банковского перевода
Баланс после внесения наличных или чека
Ограничения для получателя
Отмена перевода
Истекает срок карты
Где принимают карту
Когда придёт карта
Срок доставки карты
Привязка карты
Карта не работает
Комиссия за оплату картой
Незнакомый платёж по карте
Курс при оплате картой
Банкомат забрал карту
Комиссия за снятие наличных
Незнакомое снятие наличных
Смена PIN
Данные карты скомпрометированы
Бесконтактная оплата не работает
В каких странах доступен сервис
Отказ при оплате картой
Отказ при снятии наличных
Перевод отклонён
Незнакомое прямое списание
Лимиты одноразовой карты
Изменение личных данных
Комиссия за обмен
Обменный курс
Обмен в приложении
Лишняя сумма в выписке
Неудачный перевод
Поддерживаемые обычные валюты
Получение одноразовой виртуальной карты
Получение пластиковой карты
Запасная карта
Получение виртуальной карты
Потеря или кража карты
Потеря или кража телефона
Заказ пластиковой карты
Забыт код доступа
Платёж картой в обработке
Снятие наличных в обработке
Пополнение в обработке
Перевод в обработке
PIN заблокирован
Получение перевода
Запрос возврата денег
Платёж по карте отменён
Поддерживаемые карты и валюты
Закрытие счёта
Комиссия за пополнение переводом
Комиссия за пополнение картой
Пополнение наличными или чеком
Неудачное пополнение
Лимиты пополнения
Отмена пополнения
Как пополнить счёт картой
Двойное списание
Комиссия за перевод
Как перевести деньги на счёт
Получателю не пришёл перевод
Срок перевода
Не удаётся подтвердить личность
Как подтвердить личность
Подтверждение источника средств
Проверка пополнения
Виртуальная карта не работает
Visa или Mastercard
Зачем подтверждать личность
Банкомат выдал неверную сумму
Курс при снятии наличных""".splitlines()


def build():
    source = load("source.json")
    names = source["names"]
    require(len(TITLES) == len(names) == 77, "Translations")
    labels = source["labels"]
    records = main(REPORTS)
    require(records == load("summary.json"), "BERT results")
    fixed = load("fixed-linux.json")
    fixed_report("linux", labels)
    rows = []
    for i, name in enumerate(names):
        rows.append(dict(title=TITLES[i], key=name, n=source["train_labels"].count(i), scores=[]))
    for seed, t in zip(SEEDS, fixed["trials"], strict=True):
        a = load(f"repair-{seed}.json")
        for pre, post in [(a["original"]["pred"], a["now"]["pred"])] + [
            (fixed["before"][k], t["now"][k]) for k in ("centroid", "ridge")
        ]:
            before = metrics(labels, pre)
            after = metrics(labels, post)
            for i, row in enumerate(rows):
                changes = Counter()
                errors = Counter()
                for z, u, v in zip(labels, pre, post, strict=True):
                    if z != i:
                        continue
                    if v != i:
                        errors[v] += 1
                    if u != v:
                        changes["gain" if v == i else "loss" if u == i else "other"] += 1
                row["scores"].append(
                    [
                        before["per_label_correct"][i],
                        after["per_label_correct"][i],
                        changes["gain"],
                        changes["loss"],
                        changes["other"],
                        sorted(errors.items()),
                    ]
                )
    template = (ROOT / "scripts/topics77.html.in").read_text()
    return template.replace(
        "__RESULTS__", json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    path = ROOT / "Защита/BANKING77.html"
    output = build()
    if args.write:
        path.write_text(output)
    require(output == path.read_text(), "Changed topic report")
