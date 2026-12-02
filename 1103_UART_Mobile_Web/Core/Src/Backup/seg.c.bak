/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    seg.c
  * @brief   6 digit 7-segment display, multiplexed by the 1 kHz TIM7 interrupt.
  *          The latch is written through the FSMC NE3 bank, one 16 bit word:
  *            bits 15..8 = active low digit select, bits 7..0 = segment pattern.
  ******************************************************************************
  */
/* USER CODE END Header */

#include "seg.h"

/* common anode patterns, 0 = segment on, 0xFF = blank */
static const uint8_t seg_code[10] =
{
  0xC0U, 0xF9U, 0xA4U, 0xB0U, 0x99U,
  0x92U, 0x82U, 0xF8U, 0x80U, 0x90U
};

/* active low digit select, left to right (HH MM SS) */
static const uint8_t seg_sel[6] =
{
  0xFEU, 0xFDU, 0xFBU, 0xF7U, 0xEFU, 0xDFU
};

static volatile uint8_t seg_digit[6];
static volatile uint8_t seg_index;

void SEG_Init(void)
{
  uint8_t i;

  for (i = 0U; i < 6U; i++)
  {
    seg_digit[i] = 0U;
  }
  seg_index = 0U;

  /* all digits off */
  SEG_PORT = 0xFFFFU;
}

void SEG_SetTime(uint8_t hour, uint8_t minute, uint8_t second)
{
  uint32_t primask = __get_PRIMASK();

  __disable_irq();
  seg_digit[0] = (uint8_t)(hour / 10U);
  seg_digit[1] = (uint8_t)(hour % 10U);
  seg_digit[2] = (uint8_t)(minute / 10U);
  seg_digit[3] = (uint8_t)(minute % 10U);
  seg_digit[4] = (uint8_t)(second / 10U);
  seg_digit[5] = (uint8_t)(second % 10U);
  __set_PRIMASK(primask);
}

void SEG_ScanIRQ(void)
{
  uint8_t i = seg_index;

  /* blank first so the previous digit cannot ghost into this one */
  SEG_PORT = 0xFFFFU;
  SEG_PORT = (uint16_t)(((uint16_t)seg_sel[i] << 8) | (uint16_t)seg_code[seg_digit[i]]);

  i++;
  if (i >= 6U)
  {
    i = 0U;
  }
  seg_index = i;
}
