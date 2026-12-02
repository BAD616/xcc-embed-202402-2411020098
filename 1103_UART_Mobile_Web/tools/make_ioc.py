"""Generate Lab6_ClockDHT11.ioc from the DSGLCD_Lab reference configuration.

STM32CubeMX stores its project as a flat, alphabetically sorted ``key=value``
list, so the reference file of the same board can be taken as the base and the
peripherals used by this assignment are added on top of it:

  * USART1 on PA9 / PA10, 115200 8N1, RX interrupt priority 5
  * TIM6 (PSC 8399, ARR 9999 -> 1 Hz) interrupt priority 6
  * TIM7 (PSC 83,   ARR 999  -> 1 kHz) interrupt priority 6
  * PC13 as DHT11 data line, rising / falling EXTI, priority 1
  * PE0 / PE1 / PE2 as pulled up push buttons (hour / minute / second)
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = r"E:\STM32 111\duble led111\DSGLCD_Lab\DSGLCD_Lab.ioc"
OUT = os.path.join(ROOT, "Lab6_ClockDHT11.ioc")

# ---------------------------------------------------------------- additions
ADD = {}

# peripherals
ADD["Mcu.IP4"] = "TIM6"
ADD["Mcu.IP5"] = "TIM7"
ADD["Mcu.IP6"] = "USART1"
ADD["Mcu.IPNb"] = "7"

# pins (appended after the 43 pins of the reference project)
PINS = ["PA9", "PA10", "PC13-ANTI_TAMP", "PE0", "PE1", "PE2",
        "VP_TIM6_VS_ClockSourceINT", "VP_TIM7_VS_ClockSourceINT"]
for i, pin in enumerate(PINS):
    ADD["Mcu.Pin%d" % (43 + i)] = pin
ADD["Mcu.PinsNb"] = str(43 + len(PINS))

# a timer only gets its clock source once the matching virtual pin is declared
ADD["VP_TIM6_VS_ClockSourceINT.Mode"] = "Enable_Timer"
ADD["VP_TIM6_VS_ClockSourceINT.Signal"] = "TIM6_VS_ClockSourceINT"
ADD["VP_TIM7_VS_ClockSourceINT.Mode"] = "Enable_Timer"
ADD["VP_TIM7_VS_ClockSourceINT.Signal"] = "TIM7_VS_ClockSourceINT"

# USART1
ADD["USART1.IPParameters"] = ("VirtualMode,BaudRate,WordLength,Parity,StopBits,"
                              "Mode,OverSampling")
ADD["USART1.VirtualMode"] = "VM_ASYNC"
ADD["USART1.BaudRate"] = "115200"
ADD["USART1.WordLength"] = "WORDLENGTH_8B"
ADD["USART1.Parity"] = "PARITY_NONE"
ADD["USART1.StopBits"] = "STOPBITS_1"
ADD["USART1.Mode"] = "MODE_TX_RX"
ADD["USART1.OverSampling"] = "UART_OVERSAMPLING_16"

# TIM6 : 84 MHz / 8400 / 10000 = 1 Hz
ADD["TIM6.IPParameters"] = "Prescaler,Period"
ADD["TIM6.Prescaler"] = "8399"
ADD["TIM6.Period"] = "9999"

# TIM7 : 84 MHz / 84 / 1000 = 1 kHz, drives the 6 digit multiplexing
ADD["TIM7.IPParameters"] = "Prescaler,Period"
ADD["TIM7.Prescaler"] = "83"
ADD["TIM7.Period"] = "999"

# UART pins
ADD["PA9.Mode"] = "Asynchronous"
ADD["PA9.Signal"] = "USART1_TX"
ADD["PA10.Mode"] = "Asynchronous"
ADD["PA10.Signal"] = "USART1_RX"

# DHT11 data line
ADD["PC13-ANTI_TAMP.GPIOParameters"] = "GPIO_Label,GPIO_ModeDefaultEXTI"
ADD["PC13-ANTI_TAMP.GPIO_Label"] = "DHT11_DQ"
ADD["PC13-ANTI_TAMP.GPIO_ModeDefaultEXTI"] = "GPIO_MODE_IT_RISING_FALLING"
ADD["PC13-ANTI_TAMP.Locked"] = "true"
ADD["PC13-ANTI_TAMP.Signal"] = "GPXTI13"
# shared-signal bookkeeping entry CubeMX expects for the EXTI line; ConfNb=1 plus
# the "GPIO_EXTI13" name registers the line, otherwise the edge mode is silently
# coerced to rising-only and the EXTI15_10 interrupt is dropped while loading
ADD["SH.GPXTI13.0"] = "GPIO_EXTI13"
ADD["SH.GPXTI13.ConfNb"] = "1"

# push buttons
for pin, label in (("PE0", "KEY_HOUR"), ("PE1", "KEY_MIN"), ("PE2", "KEY_SEC")):
    ADD[pin + ".GPIOParameters"] = "GPIO_PuPd,GPIO_Label"
    ADD[pin + ".GPIO_PuPd"] = "GPIO_PULLUP"
    ADD[pin + ".GPIO_Label"] = label
    ADD[pin + ".Locked"] = "true"
    ADD[pin + ".Signal"] = "GPIO_Input"

# ---------------------------------------------------------------- interrupts
# <enabled>:<preemption priority>:<sub priority>:<...>
IRQ = {}
IRQ["NVIC.EXTI15_10_IRQn"] = r"true\:1\:0\:false\:false\:true\:true\:true\:true"
IRQ["NVIC.TIM6_DAC_IRQn"] = r"true\:6\:0\:false\:false\:true\:true\:true\:true"
IRQ["NVIC.TIM7_IRQn"] = r"true\:6\:0\:false\:false\:true\:true\:true\:true"
IRQ["NVIC.USART1_IRQn"] = r"true\:5\:0\:false\:false\:true\:true\:true\:true"

# ---------------------------------------------------------------- project
MOD = {
    "Mcu.UserConstants": "",
    "ProjectManager.ProjectFileName": "Lab6_ClockDHT11.ioc",
    "ProjectManager.ProjectName": "Lab6_ClockDHT11",
    "ProjectManager.functionlistsort":
        "1-SystemClock_Config-RCC-false-HAL-false,"
        "2-MX_GPIO_Init-GPIO-false-HAL-true,"
        "3-MX_FSMC_Init-FSMC-false-HAL-true,"
        "4-MX_USART1_UART_Init-USART1-false-HAL-true,"
        "5-MX_TIM6_Init-TIM6-false-HAL-true,"
        "6-MX_TIM7_Init-TIM7-false-HAL-true",
}


def main():
    with open(SRC, "r", encoding="utf-8") as f:
        raw = f.read()

    data = {}
    for line in raw.splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        data[key] = value

    data.update(MOD)
    data.update(ADD)
    data.update(IRQ)

    # the file is written alphabetically, like CubeMX does
    header = "#MicroXplorer Configuration settings - do not modify\n"
    body = "".join("%s=%s\n" % (k, data[k]) for k in sorted(data))

    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(header + body)

    print("wrote", OUT)
    print("keys:", len(data))


if __name__ == "__main__":
    main()


