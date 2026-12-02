/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    lcd.h
  * @brief   ILI9341 (FSMC NE4 / A6) LCD driver, ALIENTEK style API.
  ******************************************************************************
  */
/* USER CODE END Header */
#ifndef __LCD_H
#define __LCD_H

#ifdef __cplusplus
extern "C" {
#endif

#include "main.h"

/* FSMC bank 4 : command when A6 = 0, data when A6 = 1 (16 bit bus, HADDR7) */
#define LCD_CMD_ADDR   0x6C000000U
#define LCD_DATA_ADDR  0x6C000080U

#define LCD_REG  (*(volatile uint16_t *)LCD_CMD_ADDR)
#define LCD_RAM  (*(volatile uint16_t *)LCD_DATA_ADDR)

/* RGB565 colours */
#define WHITE   0xFFFFU
#define BLACK   0x0000U
#define BLUE    0x001FU
#define RED     0xF800U
#define GREEN   0x07E0U
#define YELLOW  0xFFE0U
#define GRAY    0x8430U

typedef struct
{
  uint16_t width;
  uint16_t height;
  uint16_t id;
} _lcd_dev;

extern _lcd_dev lcddev;

/* text / background colours used by LCD_ShowChar() */
extern uint16_t POINT_COLOR;
extern uint16_t BACK_COLOR;

void LCD_Init(void);
void LCD_Clear(uint16_t color);
/* Fill a rectangle; the end coordinates are EXCLUSIVE (sx,sy) .. (ex-1,ey-1) */
void LCD_Fill(uint16_t sx, uint16_t sy, uint16_t ex, uint16_t ey, uint16_t color);
void LCD_DrawPoint(uint16_t x, uint16_t y);
/* size: 16 (8x16), 24 (12x24) or 32 (16x32)
   mode: 0 = draw background too, 1 = transparent (only the glyph pixels) */
void LCD_ShowChar(uint16_t x, uint16_t y, char num, uint8_t size, uint8_t mode);
void LCD_ShowString(uint16_t x, uint16_t y, uint16_t width, uint16_t height, uint8_t size, const char *p);
void LCD_ShowNum(uint16_t x, uint16_t y, uint32_t num, uint8_t len, uint8_t size);

#ifdef __cplusplus
}
#endif

#endif /* __LCD_H */
