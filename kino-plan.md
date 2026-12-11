# Кинобилеты: план системы на Python + NoSQL

> **Главное решение.** Сеанс хранит карту занятости мест **внутри одного документа MongoDB**. Поэтому захват нескольких мест — одна атомарная условная операция «всё или ничего», и двойная продажа невозможна даже при сотне одновременных запросов.
> Redis даёт кэш, сессии, распределённые локи, идемпотентность, rate limit и живое обновление схемы зала. ClickHouse копит события для отчётов. Elasticsearch ищет фильмы.

**Стек:** Python 3.12 · FastAPI · Pydantic v2 · PyMongo Async API (`AsyncMongoClient`; Motor с 2025 года устарел) · redis-py asyncio · clickhouse-connect · elasticsearch-py · pytest + testcontainers · Docker Compose · фронтенд React + Vite (минимальный).

Схемы написаны на Mermaid: GitHub, GitLab, VS Code (с расширением) и Obsidian рисуют их прямо из этого файла.

---

## Содержание

1. [Архитектура](#1-архитектура)
2. [Функциональные требования](#2-функциональные-требования)
3. [Как закрываем требования задания](#3-как-закрываем-требования-задания)
4. [Модель данных MongoDB](#4-модель-данных-mongodb)
5. [ООП: слои и классы](#5-ооп-слои-и-классы)
6. [Конкурентность: гонки и как они решены](#6-конкурентность-гонки-и-как-они-решены)
7. [Защита от неверных данных](#7-защита-от-неверных-данных)
8. [Redis](#8-redis)
9. [Аналитика в ClickHouse](#9-аналитика-в-clickhouse)
10. [Полнотекстовый поиск в Elasticsearch](#10-полнотекстовый-поиск-в-elasticsearch)
11. [API](#11-api)
12. [Структура репозитория](#12-структура-репозитория)
13. [Работа в паре, этапы, Git](#13-работа-в-паре-этапы-git)
14. [Демо и защита](#14-демо-и-защита)

---

## 1. Архитектура

```mermaid
flowchart LR
  subgraph FE["Клиент: React + Vite"]
    UI["Каталог · страница фильма<br/>схема зала · кабинет · отчёты"]
  end

  subgraph BE["Backend: FastAPI, uvicorn × N"]
    direction TB
    API["api/<br/>роутеры, Pydantic DTO, auth, ошибки"]
    SVC["services/<br/>сценарии: бронь, расписание, каталог, отчёты"]
    DOM["domain/<br/>сущности, value objects, правила, статусы"]
    INF["infra/<br/>репозитории и адаптеры"]
    API --> SVC
    SVC --> DOM
    SVC --> INF
  end

  subgraph WK["Фоновые воркеры"]
    EC["events-consumer"]
    IX["search-indexer"]
    SW["hold-sweeper"]
  end

  MDB[("MongoDB 7<br/>replica set rs0<br/>источник истины")]
  RDS[("Redis 7<br/>кэш · сессии · локи<br/>pub/sub · stream")]
  CH[("ClickHouse<br/>события и отчёты")]
  ES[("Elasticsearch<br/>поиск фильмов")]

  UI -- "REST / JSON" --> API
  API -. "SSE: изменения мест" .-> UI
  INF -- "CRUD, транзакции" --> MDB
  INF -- "GET/SET, SET NX, PUBLISH, XADD" --> RDS
  INF -- "SELECT отчётов" --> CH
  INF -- "поиск, подсказки" --> ES
  RDS -- "XREADGROUP" --> EC
  EC -- "batch INSERT" --> CH
  MDB -- "change stream" --> IX
  IX -- "index" --> ES
  SW -- "снять просроченные удержания" --> MDB
```

**Как компоненты общаются**

| Связь | Протокол | Зачем |
|---|---|---|
| Клиент → API | REST/JSON, токен сессии в заголовке `Authorization: Bearer` | всё взаимодействие |
| API → клиент | Server-Sent Events `/showtimes/{id}/seats/stream` | места меняют цвет у всех, кто смотрит на схему |
| API → MongoDB | PyMongo Async, `w: majority`, транзакции | операционные данные |
| API → Redis | redis-py asyncio | кэш, сессии, локи, идемпотентность, pub/sub, очередь событий |
| API → Redis Stream → воркер → ClickHouse | `XADD` / `XREADGROUP` / батч `INSERT` | ClickHouse любит редкие большие вставки, а не по строке на запрос |
| MongoDB → воркер → Elasticsearch | Change Streams | индекс поиска обновляется сам, API не делает двойную запись |

**Почему replica set даже на одном ноутбуке:** транзакции и change streams в MongoDB работают только на replica set. В `docker-compose.yml` поднимаем однонодовый `rs0`.

---

## 2. Функциональные требования

Роли: **гость**, **клиент**, **кассир/контролёр**, **администратор**.

| № | Требование |
|---|---|
| FR1 | Регистрация (имя, фамилия, год рождения, email, пароль) и вход. Сессии в Redis. |
| FR2 | Каталог фильмов с фильтрами (жанр, дата, город, возрастной рейтинг). Страница фильма: описание, актёры, рейтинг, ближайшие сеансы. |
| FR3 | Кинотеатры и залы со схемой мест (обычное, VIP, диван, место для коляски). Поиск ближайших кинотеатров по координатам. |
| FR4 | Администратор создаёт сеансы. В одном зале сеансы не пересекаются (длительность фильма + 15 мин уборки). |
| FR5 | Выбор мест на схеме, удержание на 10 минут, не больше 8 мест в заказе, одна активная бронь на сеанс у пользователя. |
| FR6 | Оплата (имитация) с промокодом, билеты с уникальным кодом (QR). Отмена с возвратом не позже чем за 2 часа до сеанса. |
| FR7 | Контролёр сканирует билет на входе, повторно пройти по нему нельзя. |
| FR8 | Отзыв и оценка 1–10: один на фильм, только у того, кто был на сеансе. |
| FR9 | Полнотекстовый поиск фильмов с опечатками, автодополнением и фасетами. |
| FR10 | Все действия пишутся как события; отчёты для администратора (раздел 9). |
| FR11 | Пользователь скачивает архив своих данных: профиль, брони, билеты, отзывы. |

---

## 3. Как закрываем требования задания

| Требование задания | Решение |
|---|---|
| 1. Backend + frontend через API, документация API | FastAPI + React. OpenAPI генерируется сам: `/docs` (Swagger UI), `/redoc`, файл `docs/openapi.json` в репозитории. |
| 2. Нереляционная операционная БД | MongoDB 7, replica set. |
| 3. Большая модель данных | 9 коллекций, 4 роли, встроенные и связанные документы, статусные автоматы. |
| 4. Кэш тяжёлых эндпоинтов в Redis | Страница фильма (агрегация с `$lookup`), расписание кинотеатра, отчёты ClickHouse, подсказки поиска. |
| 5. Redis для временных данных и синхронизации | Сессии, локи (`SET NX PX` + Lua), ключи идемпотентности, rate limit, pub/sub, Stream событий. |
| 6. Git | GitHub, ветки + pull request с ревью напарника, CI. |
| 7.1 Аналитика | ClickHouse, 7 отчётов. **Обязательная часть.** |
| 7.2 Полнотекстовый поиск | Elasticsearch. **Бонус:** если не успеваем, запасной вариант — текстовый индекс MongoDB. |

---

## 4. Модель данных MongoDB

### 4.1 Коллекции и связи

```mermaid
erDiagram
  USERS ||--o{ BOOKINGS : "делает"
  USERS ||--o{ REVIEWS : "пишет"
  MOVIES ||--o{ REVIEWS : "получает"
  MOVIES ||--o{ SHOWTIMES : "показывается на"
  CINEMAS ||--|{ HALLS : "содержит"
  HALLS ||--o{ SHOWTIMES : "принимает"
  SHOWTIMES ||--o{ BOOKINGS : "бронируется в"
  BOOKINGS ||--o{ TICKETS : "выпускает"
  PROMO_CODES |o--o{ BOOKINGS : "применяется к"

  USERS {
    ObjectId _id PK
    string email UK "без учёта регистра"
    string password_hash "argon2"
    string first_name
    string last_name
    int birth_year
    string role "customer / cashier / admin"
    date created_at
  }

  MOVIES {
    ObjectId _id PK
    string slug UK
    string title
    string original_title
    int duration_min
    array genres
    string age_rating "V / N-7 / N-13 / N-16 / N-18"
    array cast "встроено: name, role"
    array directors
    int rating_sum "computed pattern"
    int rating_count "computed pattern"
    string status "announced / showing / archived"
    int version "оптимистическая блокировка"
  }

  CINEMAS {
    ObjectId _id PK
    string name
    string city
    string address
    object geo "GeoJSON Point, 2dsphere"
    array amenities
  }

  HALLS {
    ObjectId _id PK
    ObjectId cinema_id FK
    string name
    string format "2D / 3D / IMAX"
    object layout "встроено: rows, seats с типом"
    int capacity
  }

  SHOWTIMES {
    ObjectId _id PK
    ObjectId movie_id FK
    ObjectId hall_id FK
    ObjectId cinema_id FK "денормализация"
    object movie "extended reference: title, duration, age"
    date starts_at
    date ends_at
    string format
    string language
    object prices "Decimal128 по типам мест"
    object seat_state "место -> s, b, u"
    int sold_count
    int capacity
    string status "OPEN / CLOSED / CANCELLED"
    int version
  }

  BOOKINGS {
    ObjectId _id PK
    ObjectId user_id FK
    ObjectId showtime_id FK
    array seats "встроено: id, type, price"
    string status "HELD / CONFIRMED / ..."
    date hold_expires_at
    decimal total
    string promo_code FK
    string idempotency_key UK
    array history "встроено: статус, время"
    date created_at
  }

  TICKETS {
    ObjectId _id PK
    string code UK "для QR"
    ObjectId booking_id FK
    ObjectId showtime_id FK
    string seat
    string status "VALID / USED / REFUNDED"
    date scanned_at
  }

  REVIEWS {
    ObjectId _id PK
    ObjectId movie_id FK
    ObjectId user_id FK
    int rating "1..10"
    string text
    date created_at
  }

  PROMO_CODES {
    ObjectId _id PK
    string code UK
    int discount_pct
    date valid_to
    int max_uses
    int used
  }
```

### 4.2 Встраивать или ссылаться: решения, которые стоит рассказать

| Где | Решение | Почему |
|---|---|---|
| `halls.layout` | **встроено** | Схема зала читается только целиком вместе с залом и почти не меняется. |
| `movies.cast` | **встроено** | Актёры нужны только на странице фильма; отдельная коллекция людей не окупается. |
| `showtimes.seat_state` | **встроено, map по id места** | Главное решение: все места сеанса в одном документе → атомарный захват нескольких мест. 300 мест × ~70 байт ≈ 21 КБ при лимите документа 16 МБ. |
| `showtimes.movie` | **extended reference** (копия названия, длительности, рейтинга) | Расписание рисуется без `$lookup`. Переименование фильма редкое → `updateMany`. |
| `showtimes.cinema_id` | **денормализация** | Частый запрос «расписание кинотеатра на дату» идёт по одному индексу. |
| `bookings.seats` | **встроено со снимком цены** | Цена на момент покупки не должна меняться, если админ поменял тариф. |
| `bookings.history` | **встроено** | Аудит переходов статуса внутри агрегата. |
| `reviews` | **отдельная коллекция** | Растёт без ограничений → в фильме нельзя (unbounded array). В фильме только `rating_sum`/`rating_count` (computed pattern). |
| `tickets` | **отдельная коллекция** | Ищутся по коду на входе, у каждого свой статус. |

### 4.3 Пример документа сеанса

`seat_state` хранит только «тронутые» места. Отсутствие ключа = место свободно.

```js
{
  _id: ObjectId("675a1c…01"),
  movie_id: ObjectId("675a0b…7f"),
  hall_id: ObjectId("675a0a…33"),
  cinema_id: ObjectId("675a0a…10"),
  movie: { title: "Interstellar", duration_min: 169, age_rating: "N-13" },
  starts_at: ISODate("2026-12-12T18:30:00Z"),
  ends_at:   ISODate("2026-12-12T21:34:00Z"),   // + 15 мин уборки
  format: "IMAX", language: "en", subtitles: "lt",
  prices: { standard: NumberDecimal("9.50"), vip: NumberDecimal("13.00"), sofa: NumberDecimal("22.00") },
  seat_state: {
    "E-7": { s: "H", b: ObjectId("675b…91"), u: ISODate("2026-12-12T17:10:00Z") }, // удержано до u
    "E-8": { s: "H", b: ObjectId("675b…91"), u: ISODate("2026-12-12T17:10:00Z") },
    "F-3": { s: "S", b: ObjectId("675b…7a") },                                      // продано
    "A-1": { s: "B" }                                                                // заблокировано админом
  },
  sold_count: 1, capacity: 112,
  status: "OPEN", version: 42, schema_v: 1
}
```

Схема зала глазами пользователя (`H` — удержано пользователем A, `S` — продано, `·` — свободно):

```
                    ═══════════ ЭКРАН ═══════════
  A   B · ·   · · · · · · · ·   · · ·
  B   · · ·   · S S · · · · ·   · · ·
  C   · · ·   · · · S S · · ·   · · ·
  D   · · S   · · · · · · · ·   · S ·
  E   · · ·   · · · H H ? · ·   · · ·     A держит E-7, E-8
  F   · · S   · · · · · · · ·   · · ·     B просит E-8, E-9 → 409 (E-8 занято)
  G   · · ·   · · · · · · · ·   · · ·
  H   ▭▭  ▭▭   ▭▭  ▭▭  ▭▭  ▭▭    ▭▭        диваны (sofa)
```

### 4.4 Индексы

| Коллекция | Индекс | Тип и зачем |
|---|---|---|
| users | `{email: 1}` | unique, collation strength 2 (без учёта регистра) |
| movies | `{slug: 1}` | unique |
| movies | `{status: 1, release_date: -1}` | каталог |
| cinemas | `{geo: "2dsphere"}` | «ближайшие ко мне» через `$near` |
| halls | `{cinema_id: 1, name: 1}` | unique: имя зала уникально в кинотеатре |
| showtimes | `{movie_id: 1, starts_at: 1}` | сеансы фильма |
| showtimes | `{cinema_id: 1, starts_at: 1}` | расписание кинотеатра |
| showtimes | `{hall_id: 1, starts_at: 1}` | проверка пересечений |
| bookings | `{user_id: 1, created_at: -1}` | «мои брони», экспорт |
| bookings | `{hold_expires_at: 1}` с `partialFilterExpression: {status: "HELD"}` | partial: только для sweeper, крошечный |
| bookings | `{idempotency_key: 1}` | unique, partial |
| bookings | `{user_id: 1, showtime_id: 1}` с partial `{status: "HELD"}` | unique: одна активная бронь на сеанс |
| tickets | `{code: 1}` | unique |
| reviews | `{movie_id: 1, user_id: 1}` | unique: один отзыв на фильм |
| reviews | `{movie_id: 1, created_at: -1}` | лента отзывов |
| promo_codes | `{code: 1}` | unique |

Каждый важный запрос проверяем через `explain("executionStats")`: в демо можно показать `IXSCAN` вместо `COLLSCAN`.

---

## 5. ООП: слои и классы

### 5.1 Слои (чистая архитектура)

```mermaid
flowchart TB
  A["api/ — FastAPI-роутеры<br/>Pydantic-схемы запросов и ответов"]
  S["services/ — сценарии использования<br/>BookingService, ScheduleService, CatalogService,<br/>AuthService, ReportService, SearchService, ExportService"]
  D["domain/ — чистый Python без БД<br/>Movie, Hall, Showtime, Booking, Ticket, User<br/>SeatId, Money, TimeRange, PricingStrategy, ошибки"]
  I["infra/ — реализации портов<br/>Mongo*Repository, RedisCache, RedisLock,<br/>RedisSessionStore, EventPublisher, ClickHouseReports, EsSearch"]
  A --> S
  S --> D
  I -. "реализует интерфейсы из domain" .-> D
  S -- "через интерфейсы (DI)" --> I
```

Правило зависимостей: `domain` ни от кого не зависит, его можно тестировать без Docker. `services` получают репозитории через конструктор (Dependency Injection через `Depends` FastAPI).

### 5.2 Диаграмма классов

```mermaid
classDiagram
  direction LR

  class SeatId {
    <<value object>>
    +str row
    +int number
    +parse(text) SeatId$
    +__str__() str
  }
  class Money {
    <<value object>>
    +Decimal amount
    +str currency
    +__add__(other) Money
    +percent_off(p) Money
  }
  class TimeRange {
    <<value object>>
    +datetime start
    +datetime end
    +overlaps(other) bool
  }

  class Hall {
    +HallId id
    +CinemaId cinema_id
    +SeatLayout layout
    +ensure_exist(seats)
    +seat_type(seat) SeatType
  }
  class Showtime {
    +ShowtimeId id
    +MovieId movie_id
    +HallId hall_id
    +TimeRange slot
    +dict prices
    +ShowtimeStatus status
    +int version
    +is_bookable(now) bool
  }
  class Booking {
    <<aggregate root>>
    +BookingId id
    +UserId user_id
    +list~BookedSeat~ seats
    +BookingStatus status
    +datetime hold_expires_at
    +new(user, showtime, seats, pricing, now)$ Booking
    +confirm(now)
    +cancel()
    +expire(now)
    +refund(now, starts_at)
    +total() Money
  }
  class BookingStatus {
    <<enumeration>>
    HELD
    CONFIRMED
    CANCELLED
    EXPIRED
    REFUNDED
  }
  class Ticket {
    +str code
    +TicketStatus status
    +scan(now)
  }

  class PricingStrategy {
    <<interface>>
    +price(seat_type, showtime) Money
  }
  class TariffPricing
  class MatineeDiscount
  class PromoCodeDiscount

  class Repository~T~ {
    <<abstract>>
    +get(id) T
    +add(entity, session)
  }
  class ShowtimeRepository {
    <<abstract>>
    +try_hold(id, seats, booking, now, until, session) bool
    +mark_sold(id, seats, booking, session) bool
    +release(id, seats, booking, session)
  }
  class MongoShowtimeRepository
  class MongoBookingRepository
  class EventPublisher {
    <<interface>>
    +publish(event)
  }
  class RedisStreamPublisher
  class UnitOfWork {
    +session
    +__aenter__()
    +__aexit__()
  }
  class BookingService {
    +hold(user, showtime_id, seats) Booking
    +confirm(user, booking_id, promo, idem_key) Booking
    +cancel(user, booking_id) Booking
  }

  Booking --> BookingStatus
  Booking "1" *-- "1..8" SeatId
  Booking --> Money
  Showtime --> TimeRange
  PricingStrategy <|.. TariffPricing
  PricingStrategy <|.. MatineeDiscount
  PricingStrategy <|.. PromoCodeDiscount
  MatineeDiscount o-- PricingStrategy : декорирует
  PromoCodeDiscount o-- PricingStrategy : декорирует
  Repository <|-- ShowtimeRepository
  ShowtimeRepository <|-- MongoShowtimeRepository
  Repository <|-- MongoBookingRepository
  EventPublisher <|.. RedisStreamPublisher
  BookingService --> ShowtimeRepository
  BookingService --> MongoBookingRepository
  BookingService --> PricingStrategy
  BookingService --> EventPublisher
  BookingService --> UnitOfWork
```

### 5.3 Паттерны, которые видно в коде

| Паттерн | Где |
|---|---|
| Repository | `Mongo*Repository` прячет MongoDB за интерфейсом домена |
| Unit of Work | `UnitOfWork` = сессия + транзакция MongoDB, `async with` |
| State | `Booking` разрешает только допустимые переходы статуса |
| Strategy + Decorator | ценообразование: тариф → скидка на утренние сеансы → промокод |
| Value Object | `SeatId`, `Money`, `TimeRange`: неизменяемые, проверяются при создании |
| Observer / Publisher | `EventPublisher` → Redis Stream → ClickHouse |
| Decorator | `@cached(...)` для кэша Redis |
| Dependency Injection | FastAPI `Depends`, в тестах подменяем репозитории фейками |
| Factory | `Booking.new(...)`, `SeatLayout.from_rows(...)` |

### 5.4 Агрегат бронирования (фрагмент)

```python
class BookingStatus(StrEnum):
    HELD = "HELD"; CONFIRMED = "CONFIRMED"; CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"; REFUNDED = "REFUNDED"

_ALLOWED = {
    BookingStatus.HELD: {BookingStatus.CONFIRMED, BookingStatus.CANCELLED, BookingStatus.EXPIRED},
    BookingStatus.CONFIRMED: {BookingStatus.REFUNDED},
}

@dataclass
class Booking:
    id: BookingId
    user_id: UserId
    showtime_id: ShowtimeId
    seats: list[BookedSeat]
    status: BookingStatus
    hold_expires_at: datetime

    def _move(self, to: BookingStatus) -> None:
        if to not in _ALLOWED.get(self.status, set()):
            raise InvalidTransition(self.status, to)          # → 409
        self.status = to

    def confirm(self, now: datetime) -> None:
        if now >= self.hold_expires_at:
            raise HoldExpired(self.id)                        # → 409
        self._move(BookingStatus.CONFIRMED)

    def refund(self, now: datetime, starts_at: datetime) -> None:
        if starts_at - now < timedelta(hours=2):
            raise TooLateToCancel(self.id)                    # → 409
        self._move(BookingStatus.REFUNDED)

    def total(self) -> Money:
        return sum((s.price for s in self.seats), Money.zero("EUR"))
```

Иерархия ошибок домена и их HTTP-коды (обработчик в `api/errors.py`, ответ в формате RFC 7807 `application/problem+json`):

| Ошибка | Код |
|---|---|
| `ValidationError` (Pydantic, value objects) | 422 |
| `NotFound` | 404 |
| `PermissionDenied` | 403 |
| `SeatsUnavailable`, `InvalidTransition`, `HoldExpired`, `ShowtimeOverlap`, `DuplicateReview`, `PromoExhausted` | 409 |
| `VersionConflict` (If-Match не совпал) | 412 |
| `RateLimited` | 429 |
| `LockBusy` | 503 + `Retry-After` |

---

## 6. Конкурентность: гонки и как они решены

### 6.1 Все гонки системы

| # | Ситуация | Механизм | Результат |
|---|---|---|---|
| 1 | Двое берут одно место | Атомарный условный `updateOne` на документе сеанса: условие «все места свободны» + `$set` всех мест | Один получает 201, остальные 409 со списком занятых мест |
| 2 | Двойной клик «Оплатить», повтор запроса после таймаута | Заголовок `Idempotency-Key`: `SET idem:{user}:{key} NX` в Redis + unique-индекс в Mongo | Одна оплата, повтор получает тот же ответ |
| 3 | Оплата в момент истечения удержания (sweeper vs пользователь) | Обе стороны делают условные обновления (`status: "HELD"`, место принадлежит этой брони) | Выигрывает ровно один, второй видит `modifiedCount = 0` |
| 4 | Два админа создают пересекающиеся сеансы в одном зале | Redis-лок `lock:hall:{id}` вокруг «проверить пересечение + вставить» (это write skew: условие на один документ тут не поможет) | Второй получает 409 `ShowtimeOverlap` |
| 5 | Последнее использование промокода | `updateOne({code, used: {$lt: max_uses}}, {$inc: {used: 1}})` в транзакции оплаты | Промокод не уйдёт в минус |
| 6 | Два админа редактируют фильм | Оптимистическая блокировка: `version` + `ETag` / `If-Match` | Второй получает 412 и перечитывает |
| 7 | Два отзыва от одного пользователя | unique `(movie_id, user_id)` → `DuplicateKeyError` | 409 |
| 8 | Сотня запросов на холодную страницу популярного фильма (cache stampede) | Перестраивает кэш только тот, кто взял `SET lock:cache:{key} NX`; TTL с джиттером | Одна агрегация вместо ста |
| 9 | Двойной проход по билету | `updateOne({code, status: "VALID"}, {$set: {status: "USED"}})` | Второй скан → 409 |

### 6.2 Гонка за место: последовательность

```mermaid
sequenceDiagram
  autonumber
  actor A as Пользователь A
  actor B as Пользователь B
  participant API as FastAPI
  participant M as MongoDB showtimes
  participant R as Redis

  par почти одновременно
    A->>API: POST /showtimes/{id}/holds [E-7, E-8]
  and
    B->>API: POST /showtimes/{id}/holds [E-8, E-9]
  end
  API->>M: updateOne — свободны ли E-7, E-8? (запрос A)
  API->>M: updateOne — свободны ли E-8, E-9? (запрос B)
  Note over M: один документ — записи идут по очереди<br/>(блокировка документа в WiredTiger)
  M-->>API: modifiedCount = 1 для A
  M-->>API: modifiedCount = 0 для B
  API->>M: insert booking HELD (та же транзакция, что и захват A)
  API-->>A: 201 Created, бронь HELD на 10 мин
  API->>M: какие из E-8, E-9 заняты?
  API-->>B: 409 Conflict, taken = [E-8]
  API->>R: PUBLISH seats.{id} E-7 E-8 = H
  R-->>B: SSE — E-7 и E-8 стали жёлтыми
```

### 6.3 Код захвата мест

`SeatId` проверен регулярным выражением `^[A-Z]{1,2}-[0-9]{1,3}$`, поэтому его безопасно подставлять в путь поля (`seat_state.E-7`): ни точки, ни `$` туда не попадут.

```python
class MongoShowtimeRepository(ShowtimeRepository):
    async def try_hold(self, sid, seats: list[SeatId], booking: BookingId,
                       now: datetime, until: datetime, session) -> bool:
        free = [{"$or": [
                    {f"seat_state.{s}": {"$exists": False}},                         # никто не трогал
                    {f"seat_state.{s}.s": "H", f"seat_state.{s}.u": {"$lt": now}},   # удержание истекло
                ]} for s in seats]
        res = await self.col.update_one(
            {"_id": sid, "status": "OPEN", "starts_at": {"$gt": now}, "$and": free},
            {"$set": {f"seat_state.{s}": {"s": "H", "b": booking, "u": until} for s in seats},
             "$inc": {"version": 1}},
            session=session,
        )
        return res.modified_count == 1          # 0 → хотя бы одно место уже занято
```

```python
class BookingService:
    async def hold(self, user: User, sid: ShowtimeId, seat_ids: list[SeatId]) -> Booking:
        showtime = await self.showtimes.get(sid)
        hall = await self.halls.get(showtime.hall_id)          # схема зала, кэш Redis
        hall.ensure_exist(seat_ids)                            # 422: такого места нет
        self.policy.check(user, showtime, seat_ids)            # ≤ 8 мест, сеанс не начался
        booking = Booking.new(user, showtime, seat_ids, self.pricing, now=self.clock.now())

        async with self.uow() as tx:                           # транзакция MongoDB
            ok = await self.showtimes.try_hold(sid, seat_ids, booking.id,
                                               tx.now, booking.hold_expires_at, tx.session)
            if not ok:
                raise SeatsUnavailable(await self.showtimes.taken(sid, seat_ids))   # 409
            await self.bookings.add(booking, tx.session)       # unique: одна HELD-бронь на сеанс

        await self.events.publish(SeatHold.from_booking(booking))
        await self.seat_feed.publish(sid, seat_ids, "H")
        return booking
```

### 6.4 Оплата: лок + идемпотентность + транзакция

```mermaid
sequenceDiagram
  autonumber
  actor U as Пользователь
  participant API as FastAPI
  participant R as Redis
  participant M as MongoDB

  U->>API: POST /bookings/{id}/confirm, Idempotency-Key k1
  API->>R: SET idem.u.k1 "processing" NX EX 86400
  alt ключ уже есть
    R-->>API: nil
    API-->>U: сохранённый ответ или 409 «ещё обрабатывается»
  else новый запрос
    API->>R: SET lock.booking.{id} token NX PX 10000
    API->>M: startTransaction (snapshot, w majority)
    API->>M: bookings — статус HELD и срок не вышел?
    API->>M: showtimes — места H этой брони меняем на S, sold_count + n
    API->>M: promo_codes — used меньше max_uses, тогда +1
    API->>M: bookings — CONFIRMED, history push
    API->>M: tickets insertMany
    API->>M: commitTransaction
    Note over API,M: при TransientTransactionError<br/>with_transaction повторяет сам
    API->>R: Lua — удалить лок, если токен наш
    API->>R: SET idem.u.k1 = ответ, DEL cache.movie..., ZINCRBY popular
    API->>R: XADD events purchase
    API-->>U: 200 OK, билеты
  end
```

### 6.5 Жизненный цикл брони и билета

```mermaid
stateDiagram-v2
  [*] --> HELD: POST holds, места становятся H
  HELD --> CONFIRMED: оплата в транзакции, места S, билеты
  HELD --> CANCELLED: пользователь отпустил места
  HELD --> EXPIRED: 10 минут без оплаты, sweeper
  CONFIRMED --> REFUNDED: отмена не позже чем за 2 часа
  CONFIRMED --> [*]: сеанс прошёл
  CANCELLED --> [*]
  EXPIRED --> [*]
  REFUNDED --> [*]
```

```mermaid
stateDiagram-v2
  [*] --> VALID: бронь оплачена
  VALID --> USED: скан на входе
  VALID --> REFUNDED: возврат брони
  USED --> [*]
  REFUNDED --> [*]
```

**Почему не TTL-индекс для удержаний:** TTL-индекс удаляет документ и срабатывает примерно раз в 60 секунд, а нам при истечении нужно ещё освободить места в *другом* документе (сеансе). Поэтому истечение **ленивое** (условие захвата считает просроченное удержание свободным) плюс `hold-sweeper` раз в 30 секунд переводит брони в `EXPIRED` и чистит `seat_state` условным `$unset`.

### 6.6 Альтернатива, которую стоит упомянуть на защите

| | Вариант A (выбран): карта мест в документе сеанса | Вариант B: документ на каждое удержанное место |
|---|---|---|
| Гарантия | условие на один документ, всё или ничего | unique-индекс `(showtime_id, seat)` |
| Несколько мест | одна операция | `insert_many` + транзакция или компенсация |
| Чтение схемы зала | 1 документ по `_id` | выборка N документов |
| Горячая премьера | все записи в один документ идут по очереди (миллисекунды, сотни в секунду хватает) | записи параллельны |
| Сложность | ниже | выше |

---

## 7. Защита от неверных данных

Четыре уровня, каждый ловит своё.

```mermaid
flowchart LR
  REQ["HTTP-запрос"] --> L1
  L1["1. Pydantic DTO<br/>типы, форматы, диапазоны,<br/>extra = forbid"] -->|422| X1(("отказ"))
  L1 --> L2["2. Домен<br/>value objects, инварианты,<br/>переходы статусов"]
  L2 -->|409 / 422| X2(("отказ"))
  L2 --> L3["3. Сервис<br/>ссылки: фильм существует,<br/>место есть в зале, права"]
  L3 -->|404 / 403| X3(("отказ"))
  L3 --> L4["4. MongoDB<br/>$jsonSchema validator,<br/>unique-индексы"]
  L4 -->|500 / 409| X4(("отказ"))
  L4 --> OK["запись"]
```

1. **Pydantic v2 на входе.** `EmailStr`, `birth_year: conint(ge=1900, le=текущий год)`, `seats: conlist(SeatIdStr, min_length=1, max_length=8)`, `rating: conint(ge=1, le=10)`, цены `Decimal` с `ge=0`, `model_config = ConfigDict(extra="forbid")` — лишние поля отклоняются.
2. **Защита от NoSQL-инъекций.** Классика: `{"email": {"$ne": null}}` вместо строки в логине. Pydantic разрешает в поле только строку, значит оператор `$ne` не пройдёт. Ключи, которые пользователь может подставить в путь поля (id места), проверяются регуляркой. Сырой JSON клиента никогда не передаётся в фильтр Mongo.
3. **Домен.** `SeatId.parse("E-7")`, `Money` не бывает отрицательным, `TimeRange` требует `start < end`, `Booking` не перейдёт из `EXPIRED` в `CONFIRMED`.
4. **Сервис.** В MongoDB нет внешних ключей, поэтому ссылочную целостность проверяем сами: зал принадлежит кинотеатру, место есть в схеме зала, фильм в статусе `showing`, отзыв пишет только посетивший сеанс.
5. **Последний рубеж — сама БД.** Валидатор `$jsonSchema` с `validationLevel: "strict"`, `validationAction: "error"` и unique-индексы. Даже баг в коде или ручная вставка через `mongosh` не запишет мусор.

```python
BOOKING_VALIDATOR = {"$jsonSchema": {
    "bsonType": "object",
    "required": ["user_id", "showtime_id", "seats", "status", "total", "created_at"],
    "properties": {
        "user_id":     {"bsonType": "objectId"},
        "showtime_id": {"bsonType": "objectId"},
        "seats": {
            "bsonType": "array", "minItems": 1, "maxItems": 8,
            "items": {
                "bsonType": "object", "required": ["id", "type", "price"],
                "properties": {
                    "id":    {"bsonType": "string", "pattern": "^[A-Z]{1,2}-[0-9]{1,3}$"},
                    "type":  {"enum": ["standard", "vip", "sofa", "wheelchair"]},
                    "price": {"bsonType": "decimal", "minimum": 0},
                },
            },
        },
        "status": {"enum": ["HELD", "CONFIRMED", "CANCELLED", "EXPIRED", "REFUNDED"]},
        "total":  {"bsonType": "decimal", "minimum": 0},
        "hold_expires_at": {"bsonType": "date"},
        "created_at":      {"bsonType": "date"},
    },
}}

await db.create_collection("bookings", validator=BOOKING_VALIDATOR,
                           validationLevel="strict", validationAction="error")
```

Плюс: пароли через argon2, rate limit на вход и на удержание мест, деньги только `Decimal` / `Decimal128` (никаких `float`), все даты в UTC.

---

## 8. Redis

| Ключ | Тип | TTL | Назначение | Инвалидация |
|---|---|---|---|---|
| `sess:{token}` | hash `{user_id, role}` | 7 дней, скользящий | сессия | `DEL` при выходе |
| `user_sess:{user_id}` | set токенов | — | выйти со всех устройств, блокировка | `DEL` всех |
| `cache:movie:{slug}` | string (JSON) | 10 мин + джиттер | страница фильма: агрегация `$lookup` сеансов и отзывов | при правке фильма, новом сеансе, продаже |
| `cache:schedule:{cinema}:{date}` | string | 60 с | расписание кинотеатра | при создании или отмене сеанса |
| `cache:hall:{id}` | string | 1 час | схема зала | при правке зала |
| `cache:report:{name}:{hash(params)}` | string | 10 мин | отчёты ClickHouse | только TTL |
| `cache:suggest:{prefix}` | string | 5 мин | автодополнение поиска | только TTL |
| `lock:hall:{id}` | string token | 5 с | создание сеансов без пересечений | Lua-скрипт по токену |
| `lock:booking:{id}` | string token | 10 с | оплата и отмена брони | Lua-скрипт по токену |
| `lock:cache:{key}` | string | 5 с | защита от cache stampede | `DEL` |
| `idem:{user}:{key}` | string (ответ) | 24 ч | идемпотентность оплаты | только TTL |
| `rl:{ip}:{route}:{minute}` | counter | 60 с | rate limit (`INCR` + `EXPIRE`) | только TTL |
| `seats.{showtime}` | pub/sub канал | — | живые изменения мест → SSE | — |
| `events` | Stream | `MAXLEN ~ 1e6` | очередь событий для ClickHouse | `XACK` воркером |
| `popular:today` | sorted set | до полуночи | «сейчас популярно», `ZINCRBY` при продаже | ключ на дату |

Схема зала (`GET /showtimes/{id}/seats`) **не кэшируется**: это одно чтение документа по `_id`, а устаревшее состояние мест хуже, чем лишний запрос. Клиенту отдаём `ETag = version`, повторный запрос без изменений получает 304.

**Распределённый лок:**

```python
RELEASE = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""

class RedisLock:
    def __init__(self, r: Redis, key: str, ttl_ms: int = 5000, wait_ms: int = 2000):
        self.r, self.key, self.ttl, self.wait = r, key, ttl_ms, wait_ms
        self.token = secrets.token_hex(16)        # чтобы не удалить чужой лок

    async def __aenter__(self):
        deadline = time.monotonic() + self.wait / 1000
        while not await self.r.set(self.key, self.token, nx=True, px=self.ttl):
            if time.monotonic() > deadline:
                raise LockBusy(self.key)          # → 503 + Retry-After
            await asyncio.sleep(0.05)
        return self

    async def __aexit__(self, *exc):
        await self.r.eval(RELEASE, 1, self.key, self.token)
```

**Кэш-декоратор:**

```python
def cached(key: str, ttl: int):
    def deco(fn):
        @wraps(fn)
        async def wrapper(self, *args, **kw):
            k = "cache:" + key.format(*args, **kw)
            if (hit := await self.redis.get(k)) is not None:
                return orjson.loads(hit)
            value = await fn(self, *args, **kw)
            await self.redis.set(k, orjson.dumps(value), ex=ttl + random.randint(0, ttl // 10))
            return value
        return wrapper
    return deco

class CatalogService:
    @cached("movie:{0}", ttl=600)
    async def movie_page(self, slug: str) -> dict:
        ...   # $match → $lookup showtimes на 7 дней (без seat_state) → $lookup 5 последних отзывов
```

Для демо ответ содержит заголовок `X-Cache: HIT/MISS`.

**Почему удержания мест не в Redis, хотя задание советует Redis для «корзин»:** у мест один источник истины — MongoDB. Если держать удержания в Redis, а продажи в Mongo, появляется двойная запись и рассинхрон при сбое между ними. Redis здесь ускоряет и синхронизирует, но не решает, чьё место.

---

## 9. Аналитика в ClickHouse

### 9.1 Поток событий

```mermaid
flowchart LR
  API["API: EventPublisher"] -- "XADD events" --> ST[("Redis Stream")]
  ST -- "XREADGROUP, пачки по 1000 или 1 с" --> C["events-consumer"]
  C -- "INSERT пачкой" --> E[("ClickHouse: events<br/>MergeTree")]
  E -- "materialized view" --> MV[("sales_daily<br/>SummingMergeTree")]
  E --> REP["ReportService"]
  MV --> REP
  REP -- "результат в кэш на 10 мин" --> RC[("Redis")]
```

Если ClickHouse недоступен, события лежат в Stream (не подтверждены через `XACK`) и догружаются потом.

**Типы событий:** `register`, `login`, `movie_view`, `search`, `seatmap_open`, `seat_hold`, `hold_released`, `hold_expired`, `checkout_start`, `purchase`, `cancel`, `refund`, `ticket_scan`, `review`, `showtime_closed` (при начале сеанса: продано и вместимость).

```sql
CREATE TABLE events (
    event_time   DateTime64(3, 'UTC'),
    event_date   Date DEFAULT toDate(event_time),
    event_type   LowCardinality(String),
    session_id   String,
    user_id      String DEFAULT '',
    user_age     UInt8  DEFAULT 0,
    movie_id     String DEFAULT '',
    cinema_id    String DEFAULT '',
    hall_id      String DEFAULT '',
    showtime_id  String DEFAULT '',
    seats        Array(String),
    amount       Decimal(10, 2) DEFAULT 0,
    capacity     UInt16 DEFAULT 0,
    device       LowCardinality(String) DEFAULT 'web'
) ENGINE = MergeTree
PARTITION BY toYYYYMM(event_date)
ORDER BY (event_type, event_date, cinema_id);

CREATE MATERIALIZED VIEW sales_daily
ENGINE = SummingMergeTree ORDER BY (day, cinema_id, movie_id) AS
SELECT toDate(event_time) AS day, cinema_id, movie_id,
       count() AS orders, sum(length(seats)) AS tickets, sum(amount) AS revenue
FROM events WHERE event_type = 'purchase'
GROUP BY day, cinema_id, movie_id;
```

### 9.2 Отчёты

| Отчёт | Что показывает | Ключевое в запросе |
|---|---|---|
| Продажи и выручка | по дням, неделям, месяцам; по кинотеатру и фильму | `sales_daily`, `toStartOfWeek` / `toStartOfMonth` |
| Заполняемость | доля проданных мест: по сеансу, залу, часу дня × дню недели | `showtime_closed`, `sold / capacity` |
| Воронка покупки | страница фильма → схема мест → удержание → оплата; доля истёкших удержаний | `windowFunnel(1800)` |
| Топ фильмов | по билетам и выручке, в разрезе возрастных групп | `multiIf(user_age < 18, …)` |
| Корзина | средний чек, мест в заказе, за сколько дней до сеанса покупают | `avg`, `quantiles` |
| Пользователи | новые регистрации и активные пользователи за период | `uniqExact(user_id)` |
| Тепловая карта мест | какие места зала покупают чаще всего | `arrayJoin(seats)` |

```sql
-- Воронка за 30 дней
SELECT level, count() AS sessions
FROM (
    SELECT session_id,
           windowFunnel(1800)(event_time,
               event_type = 'movie_view',
               event_type = 'seatmap_open',
               event_type = 'seat_hold',
               event_type = 'purchase') AS level
    FROM events
    WHERE event_date >= today() - 30
    GROUP BY session_id
)
GROUP BY level ORDER BY level;
```

**Почему не агрегации MongoDB для отчётов:** ClickHouse колоночный, сжимает и сканирует миллионы событий за доли секунды, а тяжёлые отчёты не нагружают операционную базу, в которой идут продажи.

---

## 10. Полнотекстовый поиск в Elasticsearch

- **Индекс `movies`:** `title` и `original_title` (английский и литовский анализаторы, `boost` 3), `description`, `cast.name`, `directors`, `genres` (keyword, фасет), `age_rating` (keyword), `has_showtimes_this_week` (boolean), `title.suggest` (edge n-gram для автодополнения).
- **Запрос:** `multi_match` с `fuzziness: "AUTO"` (находит «interstelar»), фильтры по жанру, рейтингу и наличию сеансов, агрегации для фасетов, подсветка совпадений.
- **Синхронизация:** воркер `search-indexer` слушает MongoDB Change Stream коллекции `movies` (и сеансов для флага `has_showtimes_this_week`), сохраняет resume token, после рестарта продолжает с того же места. API в Elasticsearch не пишет.
- **Запасной план:** `GET /search` через текстовый индекс MongoDB `{title: "text", description: "text"}` — без опечаток, но работает.

---

## 11. API

База: `/api/v1`. Документация: `/docs` (Swagger UI), `/redoc`, `docs/openapi.json` в репозитории. Ошибки в формате `application/problem+json`:

```json
{
  "type": "https://kino.local/errors/seats-unavailable",
  "title": "Seats unavailable",
  "status": 409,
  "detail": "Some seats are already taken",
  "taken": ["E-8"]
}
```

### Авторизация и профиль

| Метод | Путь | Кто | Что делает | Примечание |
|---|---|---|---|---|
| POST | `/auth/register` | гость | регистрация | 409 email занят |
| POST | `/auth/login` | гость | вход, токен сессии | rate limit 5 в минуту |
| POST | `/auth/logout` | клиент | удалить сессию | |
| GET | `/me` | клиент | профиль | |
| PATCH | `/me` | клиент | изменить профиль | |
| GET | `/me/bookings` | клиент | мои брони и билеты | |
| GET | `/me/export` | клиент | архив личных данных (JSON) | |

### Каталог и поиск

| Метод | Путь | Кто | Что делает | Примечание |
|---|---|---|---|---|
| GET | `/movies` | все | список с фильтрами и пагинацией | кэш 60 с |
| GET | `/movies/{slug}` | все | страница фильма с сеансами на 7 дней | кэш 10 мин |
| GET | `/movies/{id}/showtimes` | все | сеансы фильма по городу и дате | кэш 60 с |
| GET | `/movies/{id}/reviews` | все | отзывы, курсорная пагинация | |
| POST | `/movies/{id}/reviews` | клиент | отзыв и оценка | 403 не был на сеансе, 409 повтор |
| GET | `/search` | все | полнотекстовый поиск с фасетами | Elasticsearch |
| GET | `/search/suggest` | все | автодополнение | кэш 5 мин |
| GET | `/cinemas` | все | список, `?near=lat,lng`, `?city=` | `$near` по 2dsphere |
| GET | `/cinemas/{id}` | все | кинотеатр и залы | |
| GET | `/cinemas/{id}/schedule` | все | расписание на дату | кэш 60 с |
| GET | `/popular` | все | популярное сегодня | sorted set Redis |

### Сеансы, брони, билеты

| Метод | Путь | Кто | Что делает | Примечание |
|---|---|---|---|---|
| GET | `/showtimes/{id}` | все | сеанс и цены | |
| GET | `/showtimes/{id}/seats` | все | схема зала и состояние мест | без кэша, `ETag` |
| GET | `/showtimes/{id}/seats/stream` | все | SSE: изменения мест | Redis pub/sub |
| POST | `/showtimes/{id}/holds` | клиент | удержать места → бронь HELD | 201 / 409 / 422 |
| DELETE | `/bookings/{id}/hold` | клиент | отпустить места | |
| POST | `/bookings/{id}/confirm` | клиент | оплатить, промокод | `Idempotency-Key`, лок |
| POST | `/bookings/{id}/cancel` | клиент | отмена с возвратом | 409 позже чем за 2 ч |
| GET | `/bookings/{id}` | владелец | бронь и билеты | |
| GET | `/tickets/{code}` | владелец, кассир | билет для QR | |
| POST | `/tickets/{code}/scan` | кассир | отметить вход | 409 уже использован |

### Администрирование

| Метод | Путь | Что делает | Примечание |
|---|---|---|---|
| POST | `/admin/movies` | добавить фильм | |
| PATCH | `/admin/movies/{id}` | изменить фильм | `If-Match: version` → 412 |
| POST | `/admin/cinemas` | добавить кинотеатр | |
| POST | `/admin/cinemas/{id}/halls` | добавить зал со схемой мест | |
| POST | `/admin/showtimes` | создать сеанс | лок зала, 409 пересечение |
| PATCH | `/admin/showtimes/{id}` | изменить или отменить сеанс | отмена → возврат всех броней |
| POST | `/admin/showtimes/{id}/block-seats` | заблокировать сломанные места | |
| POST | `/admin/promo-codes` | создать промокод | |

### Отчёты (админ, всё кэшируется в Redis на 10 минут)

| Метод | Путь | Параметры |
|---|---|---|
| GET | `/reports/sales` | `from`, `to`, `granularity=day/week/month`, `cinema_id`, `movie_id` |
| GET | `/reports/occupancy` | `from`, `to`, `cinema_id`, `group_by=showtime/hall/hour_weekday` |
| GET | `/reports/funnel` | `from`, `to`, `movie_id` |
| GET | `/reports/top-movies` | `from`, `to`, `by=tickets/revenue`, `age_group` |
| GET | `/reports/basket` | `from`, `to` |
| GET | `/reports/users` | `from`, `to`, `granularity` |
| GET | `/reports/seat-heatmap` | `hall_id`, `from`, `to` |
| GET | `/health` | состояние MongoDB, Redis, ClickHouse, Elasticsearch |

---

## 12. Структура репозитория

```
kino/
├── docker-compose.yml          # mongo (rs0), redis, clickhouse, elasticsearch, api, worker, web
├── .github/workflows/ci.yml    # ruff, mypy, pytest с сервисами в Docker
├── backend/
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py             # FastAPI, роутеры, обработчики ошибок, lifespan
│   │   ├── config.py           # pydantic-settings из .env
│   │   ├── api/
│   │   │   ├── deps.py         # DI: current_user, сервисы
│   │   │   ├── errors.py       # DomainError → problem+json
│   │   │   ├── schemas/        # Pydantic DTO
│   │   │   └── routers/        # auth, movies, cinemas, showtimes, bookings, tickets, admin, reports, search
│   │   ├── domain/             # чистый Python
│   │   │   ├── values.py       # SeatId, Money, TimeRange, Email
│   │   │   ├── movie.py  cinema.py  hall.py  showtime.py  booking.py  ticket.py  user.py
│   │   │   ├── pricing.py      # PricingStrategy и декораторы скидок
│   │   │   ├── ports.py        # интерфейсы репозиториев, EventPublisher, Clock
│   │   │   └── errors.py
│   │   ├── services/           # booking, schedule, catalog, auth, report, search, export
│   │   ├── infra/
│   │   │   ├── mongo/          # client, uow.py, repositories/, indexes.py, validators.py
│   │   │   ├── redis/          # cache.py, lock.py, sessions.py, idempotency.py, ratelimit.py, seat_feed.py
│   │   │   ├── clickhouse/     # client.py, schema.sql, queries/
│   │   │   ├── search/         # es client, mappings.json
│   │   │   └── events.py       # RedisStreamPublisher
│   │   └── workers/
│   │       ├── events_consumer.py
│   │       ├── search_indexer.py
│   │       └── hold_sweeper.py
│   ├── scripts/
│   │   ├── init_db.py          # коллекции, валидаторы, индексы, таблицы ClickHouse, индекс ES
│   │   ├── seed.py             # тестовые данные
│   │   └── race_demo.py        # 100 параллельных запросов на одно место
│   └── tests/
│       ├── unit/               # домен без БД
│       ├── integration/        # testcontainers: Mongo, Redis
│       └── concurrency/        # ровно один победитель
├── frontend/                   # Vite + React: каталог, фильм, схема зала, кабинет, отчёты
└── docs/
    ├── kino-plan.md            # этот файл
    ├── openapi.json
    └── presentation.pdf
```

**Тестовые данные (`seed.py`):** 3 кинотеатра (Вильнюс, Каунас, Клайпеда), 9 залов разных форматов, около 40 фильмов, сеансы на 2 недели вперёд (около 1500), 500 пользователей, исторические брони и около 300 тысяч событий за 3 месяца с датами в прошлом — чтобы отчёты выглядели осмысленно.

**Тест конкурентности:**

```python
async def test_only_one_winner(client, showtime, users):
    async def attempt(u):
        return await client.post(f"/api/v1/showtimes/{showtime}/holds",
                                 json={"seats": ["E-8"]}, headers=u.auth)
    results = await asyncio.gather(*(attempt(u) for u in users[:100]))
    codes = Counter(r.status_code for r in results)
    assert codes == {201: 1, 409: 99}
```

---

## 13. Работа в паре, этапы, Git

### Кто что делает

| | Участник 1: бронирование и данные | Участник 2: каталог, аналитика, интерфейс |
|---|---|---|
| Домен | `Booking`, `Showtime`, `Hall`, value objects, ценообразование | `Movie`, `Cinema`, `User`, `Review` |
| MongoDB | валидаторы, индексы, `UnitOfWork`, репозитории броней и сеансов | репозитории каталога, агрегации страницы фильма |
| Redis | локи, идемпотентность, сессии, rate limit, SSE | кэш с инвалидацией, популярное |
| Сценарии | удержание, оплата, отмена, sweeper, билеты, сканирование | каталог, расписание с проверкой пересечений, отзывы, экспорт |
| Третья БД | — | события → ClickHouse, 7 отчётов, Elasticsearch |
| Прочее | тесты конкурентности, `race_demo.py` | фронтенд, `seed.py` |
| Вместе | `docker-compose`, документация API, презентация, репетиция демо | |

### Этапы

```mermaid
flowchart LR
  E1["1. Каркас<br/>репозиторий, compose с rs0,<br/>FastAPI, CI"] --> E2["2. Каталог<br/>фильмы, кинотеатры, залы,<br/>сеансы, валидаторы, сид"]
  E2 --> E3["3. Бронирование<br/>удержание, оплата, отмена,<br/>sweeper, тест гонки"]
  E2 --> E4["4. Redis<br/>сессии, кэш, rate limit, SSE"]
  E3 --> E5["5. Аналитика<br/>события, ClickHouse, отчёты"]
  E4 --> E5
  E5 --> E6["6. Поиск<br/>Elasticsearch (бонус)"]
  E5 --> E7["7. Фронтенд, данные демо,<br/>презентация, репетиция"]
  E6 --> E7
```

Этапы 3 и 4 идут параллельно: каждый участник ведёт свой.

### Git

- `main` защищена, работа в ветках `feat/booking-hold`, `feat/clickhouse-reports` и т. п.
- Каждый pull request смотрит напарник; CI (ruff, mypy, pytest) должен быть зелёным.
- Сообщения коммитов в стиле Conventional Commits: `feat:`, `fix:`, `test:`, `docs:`.
- `.env` в `.gitignore`, в репозитории только `.env.example`.

---

## 14. Демо и защита

### Презентация (10 минут)

| Время | Что | Опора |
|---|---|---|
| 0:00–2:00 | Архитектура и как общаются компоненты | схема из раздела 1 |
| 2:00–4:30 | Модель данных: коллекции, встраивание против ссылок, индексы, гонка за место | разделы 4 и 6 |
| 4:30–6:00 | API: группы эндпоинтов, коды ошибок, кэш, Swagger | раздел 11 и `/docs` |
| 6:00–10:00 | Демо | ниже |

### Сценарий демо (около 4 минут)

1. **Поиск** «interstelar» с опечаткой → фильм находится, фасет по жанру. *(Elasticsearch)*
2. **Страница фильма:** первый запрос `X-Cache: MISS`, второй `HIT`. *(Redis)*
3. **Схема зала в двух окнах.** A выбирает E-7 и E-8 → у B эти места желтеют сразу. *(SSE + pub/sub)*
4. B пытается взять E-8 → «место уже занято», подсветка. *(409)*
5. **`race_demo.py`:** 100 параллельных запросов на одно место → `201 × 1`, `409 × 99`, в MongoDB одно удержание. *(атомарный updateOne)*
6. **Оплата с промокодом, двойной клик** → одна бронь, билеты с кодами. *(идемпотентность + транзакция)*
7. **Отчёты:** продажи по дням, заполняемость по часам, воронка. *(ClickHouse)*
8. **Экспорт** личных данных в JSON.

### Вопросы, к которым стоит подготовиться

**Почему MongoDB, а не PostgreSQL?** Данные читаются агрегатами: сеанс с картой мест, зал со схемой, фильм с актёрами. Документ отдаёт агрегат за одно чтение, схема гибкая для разных форматов залов, а атомарность одного документа закрывает главную гонку без транзакций. Там, где меняется несколько документов (оплата), используем транзакции.

**Что будет, если упадёт Redis?** Кэш: читаем напрямую из MongoDB, медленнее, но работает. Сессии: пользователям придётся войти заново (включаем AOF, чтобы этого почти не было). Места: гарантию даёт условие в MongoDB, не Redis. Создание сеансов и оплата без лока вернут 503 с `Retry-After`.

**Зачем у лока токен и TTL?** Токен — чтобы процесс не снял чужой лок после того, как его собственный истёк. TTL — чтобы упавший процесс не держал лок вечно. Ограничение: при долгой паузе процесса лок может истечь раньше, поэтому последняя линия — условные записи в MongoDB (`version`, `status`), они работают как fencing token.

**Транзакции в MongoDB?** Только на replica set; `readConcern: snapshot`, `writeConcern: majority`; `with_transaction` сам повторяет при `TransientTransactionError` и `UnknownTransactionCommitResult`.

**Не станет ли документ сеанса узким местом на премьере?** Записи в один документ идут по очереди, но каждая занимает миллисекунды — сотни удержаний в секунду хватает с запасом. Если бы не хватало, переходим на вариант B (документ на место, unique-индекс).

**Как кэш не отдаёт устаревшие данные?** Явная инвалидация при записи плюс короткие TTL; состояние мест не кэшируется совсем.

**Как обновляется денормализованное название фильма в сеансах?** `updateMany({movie_id}, {$set: {"movie.title": ...}})` при переименовании; операция редкая, а чтений расписания тысячи.

**Почему события не сразу в ClickHouse?** ClickHouse плохо переносит много мелких вставок: каждая создаёт кусок данных на диске. Redis Stream копит события, воркер пишет пачками.
