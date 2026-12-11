// Shapes of the API responses the pages use (see /docs for all of them).

export type Role = 'customer' | 'staff' | 'admin'

export type User = {
  id: string
  name: string
  surname: string
  birth_year: number
  email: string
  role: Role
}

export type Cinema = { id: string; name: string; city: string }

export type Movie = {
  id: string
  title: string
  description: string
  genres: string[]
  duration_min: number
  age_rating: string
  release_date: string
  languages: string[]
  poster_url: string | null
  cast: { name: string; character: string }[]
  directors: string[]
}

export type Prices = { standard: string; vip: string; wheelchair: string }

export type ScheduleItem = {
  id: string
  starts_at: string
  ends_at: string
  format: string
  language: string
  subtitles: string | null
  prices: Prices
  movie: { id: string; title: string; duration_min: number; age_rating: string; genres: string[] }
  cinema: { id: string; name: string; city: string }
  hall: { id: string; name: string }
}

export type Schedule = { date: string; timezone: string; screenings: ScheduleItem[] }

export type MoviePage = { movie: Movie; screenings: ScheduleItem[] }

export type Screening = {
  id: string
  movie_id: string
  hall_id: string
  cinema_id: string
  starts_at: string
  format: string
  language: string
  status: 'scheduled' | 'cancelled'
}

export type SeatState = 'free' | 'held' | 'yours' | 'sold'

export type SeatMap = {
  screening_id: string
  hall_name: string
  starts_at: string
  rows: { row: string; seats: { id: string; number: number; type: string; price: string; state: SeatState }[] }[]
  your_holds: { seat: string; expires_in: number }[]
}

export type Ticket = { code: string; seat: string; seat_type: string; price: string; scanned_at: string | null }

export type Order = {
  id: string
  screening_id: string
  screening_starts_at: string
  status: 'paid' | 'refunded'
  tickets: Ticket[]
  promo_code: string | null
  discount_percent: number
  total: string
  created_at: string
  refundable_until: string
}

export type Review = { id: string; author: string; rating: number; text: string; created_at: string }

export type Rating = { average: number | null; count: number }

// Reports (FR12)

type Range = { date_from: string; date_to: string; timezone: string }

export type SalesReport = Range & { rows: { period: string; name: string | null; tickets: number; revenue: string }[] }
export type OccupancyReport = Range & {
  rows: { key: string; label: string; screenings: number; seats: number; sold: number; occupancy_percent: number }[]
}
export type PopularReport = Range & {
  movies: { movie_id: string; title: string | null; tickets: number; revenue: string }[]
  genres: { genre: string; tickets: number }[]
}
export type FunnelReport = Range & {
  movie_views: number
  holds: number
  purchases: number
  holds_without_purchase: number
  abandoned_percent: number
}
export type TicketPriceReport = Range & {
  orders: number
  tickets: number
  average_order_total: string | null
  seat_types: { seat_type: string; tickets: number; percent: number }[]
}
export type AudienceReport = Range & { rows: { age_group: string; genre: string; tickets: number }[] }
export type RegistrationReport = Range & { rows: { period: string; registrations: number }[] }
