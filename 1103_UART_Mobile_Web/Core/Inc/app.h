/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    app.h
  * @brief   Application layer: text telemetry (ENV / ERR / ACK / TIME), the
  *          seven byte time frame with a 0xFF resynchronisation probe, the
  *          1 Hz software clock, keys, DHT11 and LCD refresh.
  ******************************************************************************
  */
/* USER CODE END Header */
#ifndef __APP_H
#define __APP_H

#ifdef __cplusplus
extern "C" {
#endif

#include "main.h"

/* 128 entries, one slot always kept free, so 127 bytes may be queued */
#define APP_RXQ_SIZE   128U

/* the seven byte frame of the laboratory assignment */
#define APP_FRAME_LEN  7U

/* 0xFF is never a legal date field, so it doubles as the resynchronisation
 * probe defined in PROTOCOL.md */
#define APP_PROBE_BYTE 0xFFU

/* firmware version reported by READY */
#define APP_FW_VERSION "1.0"

/* Extension, not required by the basic assignment: roll the date and the week
 * day over at midnight, so that the display keeps a real calendar instead of
 * freezing the date it was started with.  Set to 0 to get the plain basic
 * behaviour (midnight only clears the hour). */
#define APP_AUTO_CALENDAR      1

/* Extension: restart the 1 Hz time base the moment a valid frame is applied.
 * The host tool sends the frame right after a full second of the PC clock, so
 * every re-sync also re-phases the tick and the sub second offset stays small
 * instead of drifting by up to one second per sync. */
#define APP_SYNC_PHASE         1

/* Extension: start from the moment this firmware was compiled (Beijing time,
 * taken from __DATE__ / __TIME__, weekday derived from the date).  Without a
 * PC on the UART the board therefore powers up close to the real date instead
 * of a fixed 2026-01-01. */
#define APP_INIT_FROM_BUILD    1

typedef struct
{
  /* wall clock, the year is stored as the last two digits only */
  uint8_t year;      /* 0 .. 99, displayed as 20xx      */
  uint8_t month;     /* 1 .. 12                         */
  uint8_t day;       /* 1 .. 31, month/leap aware       */
  uint8_t week;      /* 1 .. 7, 1 = Monday              */
  uint8_t hour;      /* 0 .. 23                         */
  uint8_t minute;    /* 0 .. 59                         */
  uint8_t second;    /* 0 .. 59                         */

  /* statistics requested by the assignment */
  uint32_t ack_count;      /* text ACK counter, wraps at 2^32     */
  uint32_t sample_seq;     /* ENV / ERR sequence, starts at 1     */
  uint32_t env_sent;       /* ENV lines transmitted               */
  uint32_t err_sent;       /* ERR lines transmitted               */
  uint32_t time_ok;        /* TIME,OK confirmations sent          */
  uint32_t time_invalid;   /* TIME,INVALID results sent           */
  uint32_t uart_bytes;     /* bytes removed from the queue        */
  uint32_t uart_frames;    /* well formed frames applied          */
  uint32_t uart_errors;    /* HAL reported UART errors            */
  uint32_t uart_rejects;   /* complete frames rejected            */
  uint32_t uart_overflows; /* bytes lost because the queue was full */
} App_ClockTypeDef;

extern App_ClockTypeDef app_clock;

/* called once from main() before the timers are started */
void App_Init(void);
/* arm the first reception of USART1 and announce the firmware */
void App_UartStart(void);

/* called from the USART1 interrupt context, queues one byte only */
void App_RxIRQ(uint8_t byte);
/* called from HAL_UART_ErrorCallback() */
void App_UartErrorIRQ(void);

/* main loop work: one received byte, keys, DHT11 state machine, LCD refresh */
void App_Task(void);
/* called by the TIM6 interrupt, advances the clock by one second */
void App_Tick1Hz(void);

#ifdef __cplusplus
}
#endif

#endif /* __APP_H */
