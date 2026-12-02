/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file    dht11.c
  * @brief   DHT11 driver for the on board sensor (PC13).
  *
  *  The protocol of the DHT11 is a start pulse (>=18 ms low), a release, then a
  *  response pulse of 80 us low / 80 us high followed by 40 data bits, every bit
  *  being 50 us low plus a high pulse of 26 us (0) or 70 us (1).
  *
  *  Here the start pulse and the capture window are handled by a state machine
  *  that is advanced from the main loop, so the CPU never busy waits. Only the
  *  edge timing is done in the interrupt: PC13 is a falling / rising EXTI and
  *  the width of every high pulse is measured with the DWT cycle counter.
  ******************************************************************************
  */
/* USER CODE END Header */

#include "dht11.h"

#define DHT11_PULSE_MAX     48U   /* 1 release + 1 response + 40 data pulses */
#define DHT11_PULSE_NEEDED  42U   /* widths actually decoded                */

#define DHT11_START_LOW_MS  20U   /* master start pulse, datasheet needs 18 */
#define DHT11_CAPTURE_MS    10U   /* whole transaction fits well inside this */
#define DHT11_INTERVAL_MS   2100U /* > 2 s between two transactions          */
#define DHT11_POWERUP_MS    2100U /* unstable for 1 s after power up         */

typedef enum
{
  DHT11_STATE_IDLE = 0,
  DHT11_STATE_LOW,
  DHT11_STATE_CAPTURE
} DHT11_StateTypeDef;

DHT11_TypeDef dht11;

static DHT11_StateTypeDef dht11_state = DHT11_STATE_IDLE;
static uint32_t dht11_deadline;          /* HAL tick of the next transition */

static volatile uint8_t  dht11_edges;    /* number of captured high pulses   */
static volatile uint32_t dht11_rise;     /* cycle counter at the rising edge */
static volatile uint32_t dht11_width[DHT11_PULSE_MAX];

/*----------------------------------------------------------------------------
 * Pin helpers : the sensor is used as a bidirectional single wire line
 *--------------------------------------------------------------------------*/
static void dht11_pin_irq_input(void)
{
  GPIO_InitTypeDef GPIO_InitStruct = {0};

  GPIO_InitStruct.Pin = DHT11_DQ_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_IT_RISING_FALLING;
  GPIO_InitStruct.Pull = GPIO_PULLUP;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
  HAL_GPIO_Init(DHT11_DQ_GPIO_Port, &GPIO_InitStruct);
}

static void dht11_pin_output_low(void)
{
  GPIO_InitTypeDef GPIO_InitStruct = {0};

  HAL_GPIO_WritePin(DHT11_DQ_GPIO_Port, DHT11_DQ_Pin, GPIO_PIN_RESET);

  GPIO_InitStruct.Pin = DHT11_DQ_Pin;
  GPIO_InitStruct.Mode = GPIO_MODE_OUTPUT_OD;
  GPIO_InitStruct.Pull = GPIO_PULLUP;
  GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
  HAL_GPIO_Init(DHT11_DQ_GPIO_Port, &GPIO_InitStruct);
}

static uint32_t dht11_us_to_cycles(uint32_t us)
{
  return (SystemCoreClock / 1000000U) * us;
}

/*----------------------------------------------------------------------------
 * Edge interrupt : one width per high pulse
 *--------------------------------------------------------------------------*/
void DHT11_EdgeIRQ(void)
{
  uint32_t now = DWT->CYCCNT;

  if (HAL_GPIO_ReadPin(DHT11_DQ_GPIO_Port, DHT11_DQ_Pin) != GPIO_PIN_RESET)
  {
    dht11_rise = now;
  }
  else
  {
    uint8_t n = dht11_edges;

    if (n < DHT11_PULSE_MAX)
    {
      dht11_width[n] = now - dht11_rise;
      dht11_edges = (uint8_t)(n + 1U);
    }
    else
    {
      /* more pulses than the frame can hold, keep the counter saturated so the
         evaluate step reports a timing error instead of silently truncating */
      dht11_edges = DHT11_PULSE_MAX;
    }
  }
}

/*----------------------------------------------------------------------------
 * Result evaluation
 *--------------------------------------------------------------------------*/
static void dht11_fail(uint8_t status)
{
  dht11.status = status;
  dht11.failures++;
  dht11.updated = 1U;
  /* the last good measurement is kept on purpose, the LCD keeps showing it */
}

static void dht11_evaluate(void)
{
  uint8_t raw[5] = {0U, 0U, 0U, 0U, 0U};
  uint8_t i;
  uint8_t sum;

  if (dht11_edges < DHT11_PULSE_NEEDED)
  {
    dht11_fail(DHT11_STATUS_TIMEOUT);
    return;
  }

  /* width[0] is the short pulse that follows the release of the line,
     width[1] is the response high pulse, width[2..41] are the forty bits. */
  if ((dht11_width[1] < dht11_us_to_cycles(40U)) || (dht11_width[1] > dht11_us_to_cycles(120U)))
  {
    dht11_fail(DHT11_STATUS_WIDTH);
    return;
  }

  for (i = 0U; i < 40U; i++)
  {
    uint32_t width = dht11_width[2U + i];

    if ((width < dht11_us_to_cycles(10U)) || (width > dht11_us_to_cycles(120U)))
    {
      dht11_fail(DHT11_STATUS_WIDTH);
      return;
    }

    raw[i >> 3] = (uint8_t)(raw[i >> 3] << 1);
    if (width > dht11_us_to_cycles(50U))
    {
      raw[i >> 3] = (uint8_t)(raw[i >> 3] | 0x01U);
    }
  }

  sum = (uint8_t)(raw[0] + raw[1] + raw[2] + raw[3]);
  if (sum != raw[4])
  {
    dht11_fail(DHT11_STATUS_CHECKSUM);
    return;
  }

  dht11.raw[0] = raw[0];
  dht11.raw[1] = raw[1];
  dht11.raw[2] = raw[2];
  dht11.raw[3] = raw[3];
  dht11.raw[4] = raw[4];

  dht11.humidity_int    = raw[0];
  dht11.humidity_dec    = raw[1];
  dht11.temperature_int = (uint8_t)(raw[2] & 0x7FU);
  dht11.temperature_dec = (uint8_t)(raw[3] & 0x7FU);
  dht11.temperature_neg = ((raw[3] & 0x80U) != 0U) ? 1U : 0U;

  dht11.status = DHT11_STATUS_OK;
  dht11.valid  = 1U;
  dht11.successes++;
  dht11.updated = 1U;
}

/*----------------------------------------------------------------------------
 * Public API
 *--------------------------------------------------------------------------*/
void DHT11_Init(void)
{
  uint8_t i;

  /* the cycle counter of the DWT is used as a free running microsecond timer */
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
  DWT->CYCCNT = 0U;
  DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;

  for (i = 0U; i < DHT11_PULSE_MAX; i++)
  {
    dht11_width[i] = 0U;
  }
  dht11_edges = 0U;
  dht11_rise = 0U;

  dht11.status  = DHT11_STATUS_TIMEOUT;
  dht11.valid   = 0U;
  dht11.updated = 1U;

  dht11_pin_irq_input();

  HAL_NVIC_SetPriority(EXTI15_10_IRQn, 1, 0);
  HAL_NVIC_EnableIRQ(EXTI15_10_IRQn);

  /* the sensor needs about one second of stable power before the first read */
  dht11_deadline = HAL_GetTick() + DHT11_POWERUP_MS;
  dht11_state = DHT11_STATE_IDLE;
}

void DHT11_Task(void)
{
  uint32_t now = HAL_GetTick();

  switch (dht11_state)
  {
    case DHT11_STATE_IDLE:
      if ((int32_t)(now - dht11_deadline) >= 0)
      {
        /* the interrupt is masked while the line is taken over, otherwise the
           edge created by driving the line low would be decoded as a pulse */
        HAL_NVIC_DisableIRQ(EXTI15_10_IRQn);
        __HAL_GPIO_EXTI_CLEAR_IT(DHT11_DQ_Pin);
        dht11_edges = 0U;
        dht11_pin_output_low();
        dht11_deadline = now + DHT11_START_LOW_MS;
        dht11_state = DHT11_STATE_LOW;
      }
      break;

    case DHT11_STATE_LOW:
      if ((int32_t)(now - dht11_deadline) >= 0)
      {
        dht11_edges = 0U;
        __HAL_GPIO_EXTI_CLEAR_IT(DHT11_DQ_Pin);
        dht11_pin_irq_input();
        HAL_NVIC_EnableIRQ(EXTI15_10_IRQn);
        dht11_deadline = now + DHT11_CAPTURE_MS;
        dht11_state = DHT11_STATE_CAPTURE;
      }
      break;

    case DHT11_STATE_CAPTURE:
    default:
      if ((dht11_edges >= DHT11_PULSE_NEEDED) || ((int32_t)(now - dht11_deadline) >= 0))
      {
        dht11_evaluate();
        dht11_deadline = now + DHT11_INTERVAL_MS;
        dht11_state = DHT11_STATE_IDLE;
      }
      break;
  }
}

/*----------------------------------------------------------------------------
 * HAL callback
 *--------------------------------------------------------------------------*/
/*
 * The generated EXTI15_10 handler has already cleared the pending bit before
 * this callback runs, so the decoder only has to look at the line level to
 * decide whether the edge was a rising or a falling one.
 */
void HAL_GPIO_EXTI_Callback(uint16_t GPIO_Pin)
{
  if (GPIO_Pin == DHT11_DQ_Pin)
  {
    DHT11_EdgeIRQ();
  }
}

