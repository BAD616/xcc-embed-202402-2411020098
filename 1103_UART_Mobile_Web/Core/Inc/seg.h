/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    seg.h
  * @brief   6 digit 7-segment display driven through the FSMC NE3 latch
  *          (GPIOE / GPIOD data bus, PG10 = NE3).
  ******************************************************************************
  */
/* USER CODE END Header */
#ifndef __SEG_H
#define __SEG_H

#ifdef __cplusplus
extern "C" {
#endif

#include "main.h"

/* FSMC bank 3 latch, one 16 bit word : high byte = digit select, low = pattern */
#define SEG_ADDR  0x68000000U
#define SEG_PORT  (*(volatile uint16_t *)SEG_ADDR)

void SEG_Init(void);
/* Publish the time to be displayed; safe to call from any context */
void SEG_SetTime(uint8_t hour, uint8_t minute, uint8_t second);
/* Advance to the next digit, called from the 1 kHz TIM7 interrupt */
void SEG_ScanIRQ(void);

#ifdef __cplusplus
}
#endif

#endif /* __SEG_H */
