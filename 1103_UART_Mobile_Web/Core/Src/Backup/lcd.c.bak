/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    lcd.c
  * @brief   ILI9341 LCD driver for the FSMC NE4 bank (320 x 240 landscape).
  *          Command / data are separated by the A6 address line.
  ******************************************************************************
  */
/* USER CODE END Header */

#include "lcd.h"
#include "lcdfont.h"

_lcd_dev lcddev;

uint16_t POINT_COLOR = BLACK;
uint16_t BACK_COLOR  = WHITE;

/*----------------------------------------------------------------------------
 * Low level access
 *--------------------------------------------------------------------------*/
static void LCD_WR_REG(uint16_t reg)
{
  LCD_REG = reg;
}

static void LCD_WR_DATA(uint16_t data)
{
  LCD_RAM = data;
}

/* Set the GRAM write window, end coordinates are inclusive */
static void LCD_SetWindow(uint16_t x0, uint16_t y0, uint16_t x1, uint16_t y1)
{
  LCD_WR_REG(0x2A);
  LCD_WR_DATA((uint16_t)(x0 >> 8));
  LCD_WR_DATA((uint16_t)(x0 & 0xFFU));
  LCD_WR_DATA((uint16_t)(x1 >> 8));
  LCD_WR_DATA((uint16_t)(x1 & 0xFFU));

  LCD_WR_REG(0x2B);
  LCD_WR_DATA((uint16_t)(y0 >> 8));
  LCD_WR_DATA((uint16_t)(y0 & 0xFFU));
  LCD_WR_DATA((uint16_t)(y1 >> 8));
  LCD_WR_DATA((uint16_t)(y1 & 0xFFU));

  LCD_WR_REG(0x2C);
}

/* Fill the whole GRAM with one colour, fastest path */
static void LCD_FillAll(uint16_t color)
{
  uint32_t total = (uint32_t)lcddev.width * (uint32_t)lcddev.height;

  LCD_SetWindow(0, 0, (uint16_t)(lcddev.width - 1U), (uint16_t)(lcddev.height - 1U));
  while (total-- != 0U)
  {
    LCD_WR_DATA(color);
  }
}

/*----------------------------------------------------------------------------
 * Initialisation
 *--------------------------------------------------------------------------*/
void LCD_Init(void)
{
  HAL_Delay(50);

  /* ILI9341 power up sequence (uses the vendor default of the reference panel) */
  LCD_WR_REG(0xCF); LCD_WR_DATA(0x00); LCD_WR_DATA(0xC1); LCD_WR_DATA(0x30);
  LCD_WR_REG(0xED); LCD_WR_DATA(0x64); LCD_WR_DATA(0x03); LCD_WR_DATA(0x12); LCD_WR_DATA(0x81);
  LCD_WR_REG(0xE8); LCD_WR_DATA(0x85); LCD_WR_DATA(0x10); LCD_WR_DATA(0x7A);
  LCD_WR_REG(0xCB); LCD_WR_DATA(0x39); LCD_WR_DATA(0x2C); LCD_WR_DATA(0x00); LCD_WR_DATA(0x34); LCD_WR_DATA(0x02);
  LCD_WR_REG(0xF7); LCD_WR_DATA(0x20);
  LCD_WR_REG(0xEA); LCD_WR_DATA(0x00); LCD_WR_DATA(0x00);
  LCD_WR_REG(0xC0); LCD_WR_DATA(0x1B);
  LCD_WR_REG(0xC1); LCD_WR_DATA(0x01);
  LCD_WR_REG(0xC5); LCD_WR_DATA(0x30); LCD_WR_DATA(0x30);
  LCD_WR_REG(0xC7); LCD_WR_DATA(0xB7);

  /* MADCTL : landscape, 320 x 240, BGR panel */
  LCD_WR_REG(0x36); LCD_WR_DATA(0x68);
  /* COLMOD : 16 bit RGB565 */
  LCD_WR_REG(0x3A); LCD_WR_DATA(0x55);

  LCD_WR_REG(0xB1); LCD_WR_DATA(0x00); LCD_WR_DATA(0x1A);
  LCD_WR_REG(0xB6); LCD_WR_DATA(0x0A); LCD_WR_DATA(0xA2);
  LCD_WR_REG(0xF2); LCD_WR_DATA(0x00);
  LCD_WR_REG(0x26); LCD_WR_DATA(0x01);

  /* positive gamma */
  LCD_WR_REG(0xE0);
  LCD_WR_DATA(0x0F); LCD_WR_DATA(0x2A); LCD_WR_DATA(0x28); LCD_WR_DATA(0x08);
  LCD_WR_DATA(0x0E); LCD_WR_DATA(0x08); LCD_WR_DATA(0x54); LCD_WR_DATA(0xA9);
  LCD_WR_DATA(0x43); LCD_WR_DATA(0x0A); LCD_WR_DATA(0x0F); LCD_WR_DATA(0x00);
  LCD_WR_DATA(0x00); LCD_WR_DATA(0x00); LCD_WR_DATA(0x00);

  /* negative gamma */
  LCD_WR_REG(0xE1);
  LCD_WR_DATA(0x00); LCD_WR_DATA(0x15); LCD_WR_DATA(0x17); LCD_WR_DATA(0x07);
  LCD_WR_DATA(0x11); LCD_WR_DATA(0x06); LCD_WR_DATA(0x2B); LCD_WR_DATA(0x56);
  LCD_WR_DATA(0x3C); LCD_WR_DATA(0x05); LCD_WR_DATA(0x10); LCD_WR_DATA(0x0F);
  LCD_WR_DATA(0x3F); LCD_WR_DATA(0x3F); LCD_WR_DATA(0x0F);

  LCD_WR_REG(0x11);              /* sleep out */
  HAL_Delay(120);
  LCD_WR_REG(0x29);              /* display on */

  /* the panel is used in the landscape orientation */
  lcddev.width  = 320U;
  lcddev.height = 240U;

  /* the controller of the reference panel is an ILI9341 (id read over FSMC is
     not reliable when the bus is left in write mode, so it is fixed here) */
  lcddev.id = 0x9341U;

  LCD_Clear(WHITE);
}

/*----------------------------------------------------------------------------
 * Primitives
 *--------------------------------------------------------------------------*/
void LCD_Clear(uint16_t color)
{
  LCD_FillAll(color);
}

void LCD_Fill(uint16_t sx, uint16_t sy, uint16_t ex, uint16_t ey, uint16_t color)
{
  uint32_t total;

  if ((sx >= ex) || (sy >= ey))
  {
    return;
  }

  LCD_SetWindow(sx, sy, (uint16_t)(ex - 1U), (uint16_t)(ey - 1U));
  total = (uint32_t)(ex - sx) * (uint32_t)(ey - sy);
  while (total-- != 0U)
  {
    LCD_WR_DATA(color);
  }
}

void LCD_DrawPoint(uint16_t x, uint16_t y)
{
  LCD_SetWindow(x, y, x, y);
  LCD_WR_DATA(POINT_COLOR);
}

/*---------------------------------------------------------------------------
 * Text
 * -------------------------------------------------------------------------*/
/* row index i of glyph idx for a given font size, 8 or 16 significant bits */
static uint16_t LCD_GlyphRow(uint8_t idx, uint8_t size, uint8_t i)
{
  switch (size)
  {
    case 16:
      return (uint16_t)asc2_1608[idx][i];
    case 24:
      return (uint16_t)(((uint16_t)asc2_2412[idx][2U * i] << 8) | asc2_2412[idx][(2U * i) + 1U]);
    default:
      return (uint16_t)(((uint16_t)asc2_3216[idx][2U * i] << 8) | asc2_3216[idx][(2U * i) + 1U]);
  }
}

static uint16_t LCD_GlyphMask(uint8_t size, uint8_t j)
{
  if (size == 16U)
  {
    return (uint16_t)(1U << (7U - j));
  }
  return (uint16_t)(1U << (15U - j));
}

void LCD_ShowChar(uint16_t x, uint16_t y, char num, uint8_t size, uint8_t mode)
{
  uint8_t idx;
  uint8_t w = (uint8_t)(size >> 1);
  uint8_t i;
  uint8_t j;

  idx = (uint8_t)(num - 0x20);
  if (idx > 94U)
  {
    idx = 0U;
  }

  if (mode == 0U)
  {
    LCD_SetWindow(x, y, (uint16_t)(x + w - 1U), (uint16_t)(y + size - 1U));
    for (i = 0U; i < size; i++)
    {
      uint16_t row = LCD_GlyphRow(idx, size, i);
      for (j = 0U; j < w; j++)
      {
        LCD_WR_DATA(((row & LCD_GlyphMask(size, j)) != 0U) ? POINT_COLOR : BACK_COLOR);
      }
    }
  }
  else
  {
    for (i = 0U; i < size; i++)
    {
      uint16_t row = LCD_GlyphRow(idx, size, i);
      for (j = 0U; j < w; j++)
      {
        if ((row & LCD_GlyphMask(size, j)) != 0U)
        {
          LCD_DrawPoint((uint16_t)(x + j), (uint16_t)(y + i));
        }
      }
    }
  }
}

void LCD_ShowString(uint16_t x, uint16_t y, uint16_t width, uint16_t height, uint8_t size, const char *p)
{
  uint16_t x0 = x;
  uint16_t limit = (uint16_t)(x + width);
  (void)height;

  while (*p != '\0')
  {
    if ((uint16_t)(x + (size >> 1)) > limit)
    {
      x = x0;
      y = (uint16_t)(y + size);
    }
    LCD_ShowChar(x, y, *p, size, 0U);
    x = (uint16_t)(x + (size >> 1));
    p++;
  }
}

void LCD_ShowNum(uint16_t x, uint16_t y, uint32_t num, uint8_t len, uint8_t size)
{
  uint8_t t;
  uint8_t en = 1U;
  uint8_t digit;
  uint32_t power = 1U;

  if (len > 10U)
  {
    len = 10U;
  }

  for (t = 0U; t < (uint8_t)(len - 1U); t++)
  {
    power *= 10U;
  }

  for (t = 0U; t < len; t++)
  {
    digit = (uint8_t)((num / power) % 10U);
    if ((en != 0U) && (digit == 0U) && (t < (uint8_t)(len - 1U)))
    {
      digit = 0xFFU;              /* blank leading zeros */
    }
    else
    {
      en = 0U;
    }

    if (digit == 0xFFU)
    {
      LCD_ShowChar((uint16_t)(x + (uint16_t)t * (uint16_t)(size >> 1)), y, ' ', size, 0U);
    }
    else
    {
      LCD_ShowChar((uint16_t)(x + (uint16_t)t * (uint16_t)(size >> 1)), y, (char)('0' + digit), size, 0U);
    }

    if (power >= 10U)
    {
      power /= 10U;
    }
  }
}
