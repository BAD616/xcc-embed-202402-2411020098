/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    app.c
  * @brief   Application layer of the assignment:
  *            - ENV / ERR telemetry sent on USART1 every DHT11 transaction,
  *            - 7 byte date/time frames received on USART1, one text
  *              ACK,<n> line per received byte,
  *            - 0xFF probe that discards a partial frame so the host can
  *              recover the packet boundary without a frame header,
  *            - TIME,OK / TIME,INVALID result after a complete frame,
  *            - 1 Hz software clock derived from TIM6 (no RTC is used),
  *            - three push buttons to adjust hour / minute / second,
  *            - DHT11 polling and LCD refresh,
  *            - 6 digit multiplexed display refreshed by TIM7.
  ******************************************************************************
  */
/* USER CODE END Header */

#include "app.h"
#include "lcd.h"
#include "seg.h"
#include "dht11.h"
#include "usart.h"
#include "tim.h"

App_ClockTypeDef app_clock;

/*---------------------------------------------------------------------------
 * Private data
 * -------------------------------------------------------------------------*/
static const char *const app_week_name[7] =
{
  "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"
};

/* single producer (interrupt) / single consumer (main loop) ring buffer */
static volatile uint8_t  s_rxq[APP_RXQ_SIZE];
static volatile uint16_t s_rx_head;
static volatile uint16_t s_rx_tail;

/* reception scratch buffer handed to HAL_UART_Receive_IT() */
static uint8_t s_rx_byte;

/* screen regions that have to be redrawn by the main loop */
static volatile uint8_t s_dirty_time;
static volatile uint8_t s_dirty_date;

static uint8_t s_frame[APP_FRAME_LEN];
static uint8_t s_frame_pos;

/*---------------------------------------------------------------------------
 * Small formatting helpers (keeps stdio out of the image)
 * -------------------------------------------------------------------------*/
static char *app_puts(char *p, const char *s)
{
  while (*s != '\0')
  {
    *p = *s;
    p++;
    s++;
  }
  return p;
}

static char *app_put2(char *p, uint8_t value)
{
  *p = (char)('0' + ((value / 10U) % 10U));
  p++;
  *p = (char)('0' + (value % 10U));
  return p + 1;
}

static char *app_putu(char *p, uint32_t value)
{
  char digits[10];
  uint8_t n = 0U;

  if (value == 0U)
  {
    *p = '0';
    return p + 1;
  }

  while ((value != 0U) && (n < 10U))
  {
    digits[n] = (char)('0' + (value % 10U));
    value /= 10U;
    n++;
  }
  while (n != 0U)
  {
    n--;
    *p = digits[n];
    p++;
  }
  return p;
}

static uint16_t app_strlen(const char *s)
{
  uint16_t len = 0U;

  while (*s != '\0')
  {
    len++;
    s++;
  }
  return len;
}

/* "2026-12-01", always ten characters */
static char *app_put_date(char *p)
{
  p = app_puts(p, "20");
  p = app_put2(p, app_clock.year);
  *p = '-';
  p++;
  p = app_put2(p, app_clock.month);
  *p = '-';
  p++;
  return app_put2(p, app_clock.day);
}

/* "16:20:03", always eight characters */
static char *app_put_time_of_day(char *p)
{
  p = app_put2(p, app_clock.hour);
  *p = ':';
  p++;
  p = app_put2(p, app_clock.minute);
  *p = ':';
  p++;
  return app_put2(p, app_clock.second);
}

/*---------------------------------------------------------------------------
 * Text telemetry (see PROTOCOL.md)
 * -------------------------------------------------------------------------*/
static const char *app_dht_status_name(uint8_t status)
{
  switch (status)
  {
    case DHT11_STATUS_OK:
      return "OK";
    case DHT11_STATUS_TIMEOUT:
      return "TIMEOUT";
    case DHT11_STATUS_WIDTH:
      return "WIDTH";
    default:
      return "CHECKSUM";
  }
}

static void app_send_line(const char *line)
{
  /* blocking is acceptable here: the line is at most 96 bytes, about 8 ms at
     115200 bit/s, and the DHT11 edge timing itself lives in the EXTI interrupt.
     The local features must keep working when nobody reads the port, so a
     timeout is simply ignored. */
  (void)HAL_UART_Transmit(&huart1, (uint8_t *)line, app_strlen(line), 100U);
}

static void app_send_ack(void)
{
  char buf[24];
  char *p = buf;

  p = app_puts(p, "ACK,");
  p = app_putu(p, app_clock.ack_count);
  *p = '\r';
  p++;
  *p = '\n';
  p++;
  *p = '\0';
  app_send_line(buf);
}

static void app_send_time_ok(void)
{
  char buf[48];
  char *p = buf;

  p = app_puts(p, "TIME,OK,");
  p = app_put_date(p);
  *p = ',';
  p++;
  p = app_put_time_of_day(p);
  *p = ',';
  p++;
  *p = (char)('0' + app_clock.week);
  p++;
  *p = '\r';
  p++;
  *p = '\n';
  p++;
  *p = '\0';
  app_clock.time_ok++;
  app_send_line(buf);
}

static void app_send_time_invalid(const char *reason)
{
  char buf[40];
  char *p = buf;

  p = app_puts(p, "TIME,INVALID,");
  p = app_puts(p, reason);
  *p = '\r';
  p++;
  *p = '\n';
  p++;
  *p = '\0';
  app_clock.time_invalid++;
  app_send_line(buf);
}

/* One line per completed DHT11 transaction: ENV when the measurement is good,
 * ERR when it failed.  The retained values are not repeated in ERR, the host
 * keeps the last good sample and its reception time. */
static void app_send_sample(void)
{
  char buf[96];
  char *p;

  app_clock.sample_seq++;

  if ((dht11.status == DHT11_STATUS_OK) && (dht11.valid != 0U))
  {
    p = buf;
    p = app_puts(p, "ENV,");
    p = app_putu(p, app_clock.sample_seq);
    *p = ',';
    p++;
    if (dht11.temperature_neg != 0U)
    {
      *p = '-';
      p++;
    }
    p = app_put2(p, dht11.temperature_int);
    *p = '.';
    p++;
    *p = (char)('0' + (dht11.temperature_dec % 10U));
    p++;
    *p = ',';
    p++;
    p = app_put2(p, dht11.humidity_int);
    *p = '.';
    p++;
    *p = (char)('0' + (dht11.humidity_dec % 10U));
    p++;
    p = app_puts(p, ",OK,");
    p = app_put_date(p);
    *p = ',';
    p++;
    p = app_put_time_of_day(p);
    *p = '\r';
    p++;
    *p = '\n';
    p++;
    *p = '\0';
    app_clock.env_sent++;
  }
  else
  {
    p = buf;
    p = app_puts(p, "ERR,");
    p = app_putu(p, app_clock.sample_seq);
    *p = ',';
    p++;
    p = app_puts(p, app_dht_status_name(dht11.status));
    *p = ',';
    p++;
    p = app_put_date(p);
    *p = ',';
    p++;
    p = app_put_time_of_day(p);
    *p = '\r';
    p++;
    *p = '\n';
    p++;
    *p = '\0';
    app_clock.err_sent++;
  }

  app_send_line(buf);
}

/*---------------------------------------------------------------------------
 * LCD painting
 * -------------------------------------------------------------------------*/
static void app_draw_center(uint16_t y, uint8_t size, const char *text, uint16_t fg, uint16_t bg)
{
  uint16_t width = (uint16_t)(app_strlen(text) * (uint16_t)(size / 2U));
  uint16_t x = 0U;

  if (width < lcddev.width)
  {
    x = (uint16_t)((lcddev.width - width) / 2U);
  }

  POINT_COLOR = fg;
  BACK_COLOR = bg;
  LCD_ShowString(x, y, width, size, size, text);
}

static void app_draw_time(void)
{
  char buf[10];
  char *p = buf;

  p = app_put2(p, app_clock.hour);
  *p = ':';
  p++;
  p = app_put2(p, app_clock.minute);
  *p = ':';
  p++;
  p = app_put2(p, app_clock.second);
  *p = '\0';

  /* the time is always eight characters wide, so the green box never needs to
     be cleared before the digits are painted again */
  POINT_COLOR = RED;
  BACK_COLOR = GREEN;
  LCD_ShowString(80U, 64U, 128U, 32U, 32U, buf);
}

static void app_draw_date(void)
{
  char buf[26];
  char *p = buf;
  uint8_t week = app_clock.week;

  /* the whole line is cleared first: "Wednesday" is wider than "Monday" and
     stale characters must never be left behind */
  LCD_Fill(0U, 100U, lcddev.width, 116U, WHITE);

  p = app_puts(p, "20");
  p = app_put2(p, app_clock.year);
  *p = '-';
  p++;
  p = app_put2(p, app_clock.month);
  *p = '-';
  p++;
  p = app_put2(p, app_clock.day);
  *p = ' ';
  p++;

  if (week < 1U)
  {
    week = 1U;
  }
  if (week > 7U)
  {
    week = 7U;
  }
  p = app_puts(p, app_week_name[week - 1U]);
  *p = '\0';

  app_draw_center(100U, 16U, buf, BLUE, WHITE);
}

static void app_draw_dht(void)
{
  /* worst case: "DHT11: CHECKSUM ok=65535 err=65535" + terminator = 36 */
  char buf[48];
  char *p;

  /* temperature, x = 16 y = 120, 24 px white on blue */
  p = buf;
  p = app_puts(p, "Temp: ");
  if (dht11.valid == 0U)
  {
    p = app_puts(p, "--.- C");
  }
  else
  {
    if (dht11.temperature_neg != 0U)
    {
      *p = '-';
      p++;
    }
    p = app_put2(p, dht11.temperature_int);
    *p = '.';
    p++;
    *p = (char)('0' + dht11.temperature_dec);
    p++;
    *p = ' ';
    p++;
    *p = 'C';
    p++;
    *p = '\0';
  }
  POINT_COLOR = WHITE;
  BACK_COLOR = BLUE;
  LCD_Fill(16U, 120U, 240U, 144U, BLUE);
  LCD_ShowString(16U, 120U, 224U, 24U, 24U, buf);

  /* humidity, x = 16 y = 144 */
  p = buf;
  p = app_puts(p, "Humi: ");
  if (dht11.valid == 0U)
  {
    p = app_puts(p, "--.- %");
  }
  else
  {
    p = app_put2(p, dht11.humidity_int);
    *p = '.';
    p++;
    *p = (char)('0' + dht11.humidity_dec);
    p++;
    *p = ' ';
    p++;
    *p = '%';
    p++;
    *p = '\0';
  }
  LCD_Fill(16U, 144U, 240U, 168U, BLUE);
  LCD_ShowString(16U, 144U, 224U, 24U, 24U, buf);

  /* status line, x = 16 y = 208, 16 px */
  p = buf;
  p = app_puts(p, "DHT11: ");
  switch (dht11.status)
  {
    case DHT11_STATUS_OK:
      p = app_puts(p, "OK");
      break;
    case DHT11_STATUS_TIMEOUT:
      p = app_puts(p, "TIMEOUT");
      break;
    case DHT11_STATUS_WIDTH:
      p = app_puts(p, "WIDTH");
      break;
    default:
      p = app_puts(p, "CHECKSUM");
      break;
  }
  p = app_puts(p, " ok=");
  p = app_putu(p, dht11.successes);
  p = app_puts(p, " err=");
  p = app_putu(p, dht11.failures);
  *p = '\0';

  POINT_COLOR = WHITE;
  BACK_COLOR = BLUE;
  LCD_Fill(16U, 208U, 304U, 224U, BLUE);
  LCD_ShowString(16U, 208U, 288U, 16U, 16U, buf);
}

static void app_draw_static(void)
{
  LCD_Clear(WHITE);

  /* title, blue text on the white background, vertically centred at y = 24 */
  app_draw_center(24U, 16U, "USART Clock + DHT11 Monitor", BLUE, WHITE);

  /* lower half of the screen is blue, the DHT11 values are drawn on it */
  LCD_Fill(0U, 120U, lcddev.width, lcddev.height, BLUE);

  /* green box behind the big time, 128 x 32 px */
  LCD_Fill(80U, 64U, 208U, 96U, GREEN);

  /* the date line lives on white */
  LCD_Fill(0U, 100U, lcddev.width, 116U, WHITE);
}

/*---------------------------------------------------------------------------
 * Serial protocol
 * -------------------------------------------------------------------------*/
static uint8_t app_is_leap(uint16_t year)
{
  if (((year % 4U) == 0U) && ((year % 100U) != 0U))
  {
    return 1U;
  }
  if ((year % 400U) == 0U)
  {
    return 1U;
  }
  return 0U;
}

static uint8_t app_days_in_month(uint8_t month, uint16_t year)
{
  static const uint8_t days[12] = {31U, 28U, 31U, 30U, 31U, 30U, 31U, 31U, 30U, 31U, 30U, 31U};

  if ((month < 1U) || (month > 12U))
  {
    return 0U;
  }
  if ((month == 2U) && (app_is_leap(year) != 0U))
  {
    return 29U;
  }
  return days[month - 1U];
}

static uint8_t app_frame_valid(const uint8_t *frame)
{
  uint16_t year = (uint16_t)(2000U + frame[0]);
  uint8_t days;

  if (frame[0] > 99U)
  {
    return 0U;
  }
  if (frame[1] < 1U)
  {
    return 0U;
  }

  days = app_days_in_month(frame[1], year);
  if ((frame[2] < 1U) || (frame[2] > days))
  {
    return 0U;
  }

  if ((frame[3] < 1U) || (frame[3] > 7U))     /* week day, 1 = Monday */
  {
    return 0U;
  }
  if (frame[4] > 23U)
  {
    return 0U;
  }
  if (frame[5] > 59U)
  {
    return 0U;
  }
  if (frame[6] > 59U)
  {
    return 0U;
  }

  return 1U;
}

static void app_commit_frame(const uint8_t *frame)
{
  /* stop the second tick for the few cycles it takes to make the new time
     visible as one consistent value */
  NVIC_DisableIRQ(TIM6_DAC_IRQn);

  app_clock.year   = frame[0];
  app_clock.month  = frame[1];
  app_clock.day    = frame[2];
  app_clock.week   = frame[3];
  app_clock.hour   = frame[4];
  app_clock.minute = frame[5];
  app_clock.second = frame[6];

#if APP_SYNC_PHASE
  /* restart the 1 Hz time base so that the tick follows the host clock phase
     instead of the phase the board happened to be started with; the pending
     update flag is dropped as well, otherwise the counter reset would fire one
     extra tick and make the display jump by a second */
  __HAL_TIM_CLEAR_FLAG(&htim6, TIM_FLAG_UPDATE);
  __HAL_TIM_SET_COUNTER(&htim6, 0U);
#endif

  NVIC_EnableIRQ(TIM6_DAC_IRQn);

  app_clock.uart_frames++;
  SEG_SetTime(app_clock.hour, app_clock.minute, app_clock.second);
  s_dirty_time = 1U;
  s_dirty_date = 1U;
}

static void app_handle_byte(uint8_t byte)
{
  /* one text acknowledgement per received byte, free running counter */
  app_clock.ack_count++;
  app_send_ack();

  /* 0xFF is reserved: it can never be a legal date field and is used by the
     host to drop a partial frame after a reconnect or a reset */
  if (byte == APP_PROBE_BYTE)
  {
    if (s_frame_pos != 0U)
    {
      s_frame_pos = 0U;
      app_send_time_invalid("PROBE");
    }
    return;
  }

  s_frame[s_frame_pos] = byte;
  s_frame_pos++;

  if (s_frame_pos >= APP_FRAME_LEN)
  {
    s_frame_pos = 0U;
    if (app_frame_valid(s_frame) != 0U)
    {
      app_commit_frame(s_frame);
      app_send_time_ok();
    }
    else
    {
      app_clock.uart_rejects++;
      app_send_time_invalid("FIELD");
    }
  }
}

static void app_rx_pump(void)
{
  uint16_t tail = s_rx_tail;

  if (tail == s_rx_head)
  {
    return;
  }

  /* one byte per main loop pass, as required by the assignment */
  uint8_t byte = s_rxq[tail];
  tail++;
  if (tail >= APP_RXQ_SIZE)
  {
    tail = 0U;
  }
  s_rx_tail = tail;

  app_clock.uart_bytes++;
  app_handle_byte(byte);
}

/*---------------------------------------------------------------------------
 * Buttons
 * -------------------------------------------------------------------------*/
static void app_key_action(uint8_t index)
{
  NVIC_DisableIRQ(TIM6_DAC_IRQn);

  if (index == 0U)
  {
    app_clock.hour = (uint8_t)((app_clock.hour + 1U) % 24U);
  }
  else if (index == 1U)
  {
    app_clock.minute = (uint8_t)((app_clock.minute + 1U) % 60U);
  }
  else
  {
    app_clock.second = (uint8_t)((app_clock.second + 1U) % 60U);
  }

  NVIC_EnableIRQ(TIM6_DAC_IRQn);

  SEG_SetTime(app_clock.hour, app_clock.minute, app_clock.second);
  s_dirty_time = 1U;
}

static void app_scan_keys(void)
{
  static const uint16_t pins[3] = {KEY_HOUR_Pin, KEY_MIN_Pin, KEY_SEC_Pin};
  static GPIO_TypeDef *const ports[3] = {KEY_HOUR_GPIO_Port, KEY_MIN_GPIO_Port, KEY_SEC_GPIO_Port};
  static uint8_t  last[3] = {1U, 1U, 1U};
  static uint32_t stamp[3];
  uint8_t i;

  for (i = 0U; i < 3U; i++)
  {
    uint8_t level = (HAL_GPIO_ReadPin(ports[i], pins[i]) == GPIO_PIN_SET) ? 1U : 0U;

    if ((level == 0U) && (last[i] == 1U))
    {
      uint32_t now = HAL_GetTick();

      if ((uint32_t)(now - stamp[i]) > 150U)     /* contact debounce, 150 ms */
      {
        stamp[i] = now;
        app_key_action(i);
      }
    }
    last[i] = level;
  }
}

/*---------------------------------------------------------------------------
 * Public API
 * -------------------------------------------------------------------------*/
#if APP_INIT_FROM_BUILD
/* The compiler substitutes the build moment, for example "Nov 28 2026" and
 * "19:15:28".  That is the Beijing wall clock of the machine that built the
 * firmware, i.e. the time this project is meant to show. */
static const char app_build_date[] = __DATE__;
static const char app_build_time[] = __TIME__;

static uint8_t app_build_month(void)
{
  static const char *const names[12] =
  {
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
  };
  uint8_t month;

  for (month = 0U; month < 12U; month++)
  {
    if ((app_build_date[0] == names[month][0]) &&
        (app_build_date[1] == names[month][1]) &&
        (app_build_date[2] == names[month][2]))
    {
      return (uint8_t)(month + 1U);
    }
  }
  return 1U;
}

/* "Nov  8 2026" -> 8, "Nov 28 2026" -> 28 */
static uint8_t app_build_day(void)
{
  uint8_t day = 0U;
  uint8_t index = 4U;

  while ((index < 6U) && (app_build_date[index] == ' '))
  {
    index++;
  }
  while ((index < 6U) &&
         (app_build_date[index] >= '0') && (app_build_date[index] <= '9'))
  {
    day = (uint8_t)((day * 10U) + (uint8_t)(app_build_date[index] - '0'));
    index++;
  }
  return (day == 0U) ? 1U : day;
}

static uint16_t app_build_year(void)
{
  uint16_t year = 0U;
  uint8_t  index = 7U;

  while ((index < 11U) &&
         (app_build_date[index] >= '0') && (app_build_date[index] <= '9'))
  {
    year = (uint16_t)((year * 10U) + (uint16_t)(app_build_date[index] - '0'));
    index++;
  }
  return (year < 2000U) ? 2000U : year;
}

/* "19:15:28" -> 19, 15 or 28 by position */
static uint8_t app_build_field(uint8_t first)
{
  return (uint8_t)((((uint8_t)(app_build_time[first] - '0')) * 10U) +
                   ((uint8_t)(app_build_time[first + 1U] - '0')));
}

/* Sakamoto's method, 0 = Sunday .. 6 = Saturday, returned as 1 = Monday .. 7 */
static uint8_t app_week_from_date(uint16_t year, uint8_t month, uint8_t day)
{
  static const uint8_t offset[12] =
  {
    0U, 3U, 2U, 5U, 0U, 3U, 5U, 1U, 4U, 6U, 2U, 4U
  };
  uint16_t y = year;
  uint8_t  sunday_first;

  if (month < 3U)
  {
    y--;
  }

  sunday_first = (uint8_t)((y + (y / 4U) - (y / 100U) + (y / 400U) +
                            offset[month - 1U] + day) % 7U);
  return (sunday_first == 0U) ? 7U : sunday_first;
}
#endif /* APP_INIT_FROM_BUILD */

void App_Init(void)
{
  s_rx_head = 0U;
  s_rx_tail = 0U;
  s_frame_pos = 0U;

  app_clock.ack_count = 0U;
  app_clock.sample_seq = 0U;
  app_clock.env_sent = 0U;
  app_clock.err_sent = 0U;
  app_clock.time_ok = 0U;
  app_clock.time_invalid = 0U;
  app_clock.uart_bytes = 0U;
  app_clock.uart_frames = 0U;
  app_clock.uart_errors = 0U;
  app_clock.uart_rejects = 0U;
  app_clock.uart_overflows = 0U;

  /* power on default, the board has no battery backed RTC */
#if APP_INIT_FROM_BUILD
  {
    uint16_t year  = app_build_year();
    uint8_t  month = app_build_month();
    uint8_t  day   = app_build_day();

    /* the build date always comes from the compiler, but keep the value inside
       the range the protocol itself accepts */
    if ((month < 1U) || (month > 12U))
    {
      month = 1U;
    }
    if ((day < 1U) || (day > app_days_in_month(month, year)))
    {
      day = 1U;
    }

    app_clock.year   = (uint8_t)(year % 100U);
    app_clock.month  = month;
    app_clock.day    = day;
    app_clock.week   = app_week_from_date(year, month, day);
    app_clock.hour   = app_build_field(0U);
    app_clock.minute = app_build_field(3U);
    app_clock.second = app_build_field(6U);
  }
#else
  app_clock.year   = 26U;
  app_clock.month  = 1U;
  app_clock.day    = 1U;
  app_clock.week   = 4U;      /* 2026-01-01 is a Thursday */
  app_clock.hour   = 0U;
  app_clock.minute = 0U;
  app_clock.second = 0U;
#endif

  SEG_SetTime(app_clock.hour, app_clock.minute, app_clock.second);

  app_draw_static();
  app_draw_time();
  app_draw_date();
  app_draw_dht();

  /* DHT11_Init() marks one pseudo result so the LCD has something to paint;
     do not turn it into an ERR line before the first real transaction. */
  dht11.updated = 0U;
}

void App_UartStart(void)
{
  (void)HAL_UART_Receive_IT(&huart1, &s_rx_byte, 1U);

  /* announce the firmware once the receiver is armed (PROTOCOL.md 2.5) */
  app_send_line("READY,LAB7," APP_FW_VERSION "\r\n");
}

void App_RxIRQ(uint8_t byte)
{
  uint16_t next = (uint16_t)(s_rx_head + 1U);

  if (next >= APP_RXQ_SIZE)
  {
    next = 0U;
  }

  if (next == s_rx_tail)
  {
    /* the queue is full, drop the byte but count it */
    app_clock.uart_overflows++;
    return;
  }

  s_rxq[s_rx_head] = byte;
  s_rx_head = next;
}

void App_UartErrorIRQ(void)
{
  app_clock.uart_errors++;
}

void App_Task(void)
{
  app_rx_pump();
  app_scan_keys();

  /* the DHT11 transaction is advanced here, never inside an interrupt */
  DHT11_Task();

  if (dht11.updated != 0U)
  {
    dht11.updated = 0U;
    app_draw_dht();
    app_send_sample();
  }

  if (s_dirty_time != 0U)
  {
    s_dirty_time = 0U;
    app_draw_time();
  }

  if (s_dirty_date != 0U)
  {
    s_dirty_date = 0U;
    app_draw_date();
  }
}

#if APP_AUTO_CALENDAR
/* Roll the date over by one day, used at midnight so that the screen keeps a
 * real calendar.  The week day is advanced as well, because it is displayed
 * together with the date and would otherwise stay on the day of the sync. */
static void app_advance_date(void)
{
  uint16_t year = (uint16_t)(2000U + app_clock.year);
  uint8_t  days = app_days_in_month(app_clock.month, year);

  app_clock.day++;
  if ((days == 0U) || (app_clock.day > days))
  {
    app_clock.day = 1U;
    app_clock.month++;
    if (app_clock.month > 12U)
    {
      app_clock.month = 1U;
      app_clock.year++;
      if (app_clock.year > 99U)
      {
        app_clock.year = 0U;
      }
    }
  }

  if (app_clock.week == 0U)
  {
    app_clock.week = 1U;
  }
  else
  {
    app_clock.week = (uint8_t)((app_clock.week % 7U) + 1U);   /* 7 -> 1 */
  }

  s_dirty_date = 1U;
}
#endif /* APP_AUTO_CALENDAR */

void App_Tick1Hz(void)
{
  app_clock.second++;
  if (app_clock.second >= 60U)
  {
    app_clock.second = 0U;
    app_clock.minute++;
    if (app_clock.minute >= 60U)
    {
      app_clock.minute = 0U;
      app_clock.hour++;
      if (app_clock.hour >= 24U)
      {
        app_clock.hour = 0U;
#if APP_AUTO_CALENDAR
        /* extension: a real calendar, the month length and the leap year rule
           decide when the day rolls over, the week day follows the date */
        app_advance_date();
#endif
      }
    }
  }

  SEG_SetTime(app_clock.hour, app_clock.minute, app_clock.second);
  s_dirty_time = 1U;
}

/*---------------------------------------------------------------------------
 * HAL callbacks
 * -------------------------------------------------------------------------*/
void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
  if (htim->Instance == TIM6)
  {
    App_Tick1Hz();
  }
  else if (htim->Instance == TIM7)
  {
    SEG_ScanIRQ();
  }
}

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *huart)
{
  if (huart->Instance == USART1)
  {
    App_RxIRQ(s_rx_byte);
    /* the reception has to be armed again immediately, one byte at a time */
    (void)HAL_UART_Receive_IT(huart, &s_rx_byte, 1U);
  }
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *huart)
{
  if (huart->Instance == USART1)
  {
    App_UartErrorIRQ();
    (void)HAL_UART_Receive_IT(huart, &s_rx_byte, 1U);
  }
}
