/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    dht11.h
  * @brief   DHT11 temperature / humidity sensor driver (PC13, EXTI + DWT).
  *          Fully non blocking: DHT11_Task() advances a small state machine.
  ******************************************************************************
  */
/* USER CODE END Header */
#ifndef __DHT11_H
#define __DHT11_H

#ifdef __cplusplus
extern "C" {
#endif

#include "main.h"

/* status codes reported on the LCD and in the test record */
#define DHT11_STATUS_OK        0U   /* checksum and timing both valid       */
#define DHT11_STATUS_TIMEOUT   1U   /* not enough pulses inside the window  */
#define DHT11_STATUS_WIDTH     2U   /* one pulse width out of range         */
#define DHT11_STATUS_CHECKSUM  3U   /* the 5th byte does not match the sum  */

typedef struct
{
  uint8_t  raw[5];          /* last frame that passed every check          */
  uint8_t  humidity_int;
  uint8_t  humidity_dec;
  uint8_t  temperature_int;
  uint8_t  temperature_dec;
  uint8_t  temperature_neg; /* 1 when the sign bit of raw[3] is set        */
  uint8_t  valid;           /* 1 after the first successful transaction    */
  uint8_t  status;          /* last result, one of DHT11_STATUS_xxx        */
  uint8_t  updated;         /* set after each transaction, cleared by app  */
  uint16_t successes;
  uint16_t failures;
} DHT11_TypeDef;

extern DHT11_TypeDef dht11;

void DHT11_Init(void);
void DHT11_Task(void);
void DHT11_EdgeIRQ(void);

#ifdef __cplusplus
}
#endif

#endif /* __DHT11_H */
