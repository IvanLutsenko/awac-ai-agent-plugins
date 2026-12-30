# Отчёт по крашу PROJ-101 (issue 00000000000000000000000000000101)

## Detailed Analysis

### Краш: InflateException — векторная иконка в android:src на Android 6.0

**Базовая информация:**
- Exception: `android.view.InflateException: Binary XML file line #12: Error inflating class ImageView`
- Затронутые пользователи: 3 пользователя, 4 события
- Версии: firstSeen 7.1.0 — lastSeen 7.2.0 (build 720)
- Android API: 23 (Android 6.0) — на API 24+ не воспроизводится
- Устройство: Example Phone 6, ARM64
- Компонент: UI / список заказов (OrderListFragment)

### Анализ stack trace

```
Caused by: android.content.res.Resources$NotFoundException: File res/drawable/ic_badge.xml from drawable resource ID
  at android.content.res.Resources.loadDrawable(Resources.java:2620)
  at android.widget.ImageView.<init>(ImageView.java:145)
  at android.view.LayoutInflater.createView(LayoutInflater.java:645)
  at com.example.shop.orders.OrderListFragment.onCreateView(OrderListFragment.kt:31)
```

Строка 31 — вызов `inflate`. Источник — `item_order.xml`, строка 12: градиент внутри вектора система понимает только с API 24.

### Проверенные файлы

- `feature/orders/src/main/java/com/example/shop/orders/OrderListFragment.kt` — onCreateView, строки 25-40
- `feature/orders/src/main/res/layout/item_order.xml` — строки 8-16 (иконка заказа)
- `feature/orders/src/main/res/drawable/ic_badge.xml` — строки 1-20 (вектор с градиентом)

### Выполненные команды

```
git blame -L 8,16 origin/main -- feature/orders/src/main/res/layout/item_order.xml
git log origin/main --oneline -10 -- feature/orders/src/main/res/drawable/ic_badge.xml
git log --all --oneline --grep="PROJ-101"
git ls-tree origin/main -- feature/orders/src/main/res/drawable-v24/ic_badge.xml
```

Результаты git blame (origin/main):
- `item_order.xml:12` (android:src): `a1a1a1a1a1` — Jane Doe, 2020-02-03
- `ic_badge.xml:5` (gradient): `b2b2b2b2b2` — John Smith, 2020-04-05 (PROJ-77)

### Root cause

Система до API 24 не умеет разбирать `<gradient>` внутри `<vector>` и бросает `Resources$NotFoundException`. Разметка грузит иконку через `android:src`, то есть системным загрузчиком, а не через AppCompat.

Конфликт дают два изменения:
1. Иконка подключена через `android:src` (2020-02).
2. В иконку добавлен градиент (2020-04).

По отдельности каждое из них безопасно, вместе они крашатся на API 23.

### Предлагаемый fix

**Фикс ещё не написан**: `git log --all --grep="PROJ-101"` ничего не нашёл.

Иконку загружает AppCompat, для старых версий лежит вариант без градиента:

```xml
<!-- Before: layout/item_order.xml — системный загрузчик -->
<ImageView
    android:layout_width="24dp"
    android:layout_height="24dp"
    android:src="@drawable/ic_badge" />

<!-- After: layout/item_order.xml — загрузчик AppCompat -->
<ImageView
    android:layout_width="24dp"
    android:layout_height="24dp"
    app:srcCompat="@drawable/ic_badge" />

<!-- After: drawable/ic_badge.xml — без градиента, вариант с градиентом в drawable-v24 -->
<vector android:width="24dp" android:height="24dp"
    android:viewportWidth="24" android:viewportHeight="24">
    <path android:fillColor="#336699" android:pathData="M4,4h16v16h-16z" />
</vector>
```

На API 23 рисуется плоская иконка, на API 24+ остаётся градиент.

### Assignee

**John Smith** — добавил градиент, после которого появился краш.
- Источник: `git blame` строки 5 в `ic_badge.xml`, коммит `b2b2b2b2b2`.
- Альтернативный кандидат: Jane Doe (item_order.xml:12).

### Context & Prevention

- **Trigger**: пользователь открывает список заказов на Android 6.0 → inflate строки списка → системный загрузчик вектора → `InflateException`.
- **Why now**: градиент попал в релиз 7.1.0, раньше иконка была одноцветной. Устройств с API 23 мало, поэтому событий единицы.
- **Prevention**:
  1. Smoke-тест списка заказов на эмуляторе API 23 в CI.
  2. Lint-правило: векторы в разметке только через `app:srcCompat`.

---

## JIRA Brief

**Crash**: InflateException в списке заказов на Android 6.0
**Component**: feature/orders (layout + drawable)
**Assignee**: John Smith (git blame: ic_badge.xml:5)

**Problem**: на Android 6.0 приложение крашится при открытии списка заказов.

**Stack trace**:
```
Caused by: android.content.res.Resources$NotFoundException: File res/drawable/ic_badge.xml from drawable resource ID
  at android.content.res.Resources.loadDrawable(Resources.java:2620)
  at android.widget.ImageView.<init>(ImageView.java:145)
  at com.example.shop.orders.OrderListFragment.onCreateView(OrderListFragment.kt:31)
```

**Cause**: `item_order.xml:12` грузит через `android:src` вектор с градиентом (`ic_badge.xml:5`), который система понимает только с API 24.

**Fix**:

```xml
<!-- Before: layout/item_order.xml -->
<ImageView android:src="@drawable/ic_badge" />

<!-- After: layout/item_order.xml -->
<ImageView app:srcCompat="@drawable/ic_badge" />
```

**Reproduction**:
1. Установить APK 7.2.0 (build 720) на эмулятор API 23.
2. Открыть вкладку «Заказы».
3. Краш до показа списка.

**Firebase**: https://console.firebase.google.com/project/example-project/crashlytics/app/android:com.example.shop/issues/00000000000000000000000000000101

---

## Статус тикета

Фикс не начат. Перед закрытием тикета — убедиться:
1. Релиз с фиксом выкатили в продакшен.
2. После него событие 00000000... в Crashlytics не повторяется.
