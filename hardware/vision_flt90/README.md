# VISION FLT-90 Hardware Documentation

## Machine Specifications

- Model: VISION FLT-90
- Item Code: 874501
- Washing Capacity: 9kg
- Rated Voltage: 220-240V AC
- Frequency: 50Hz
- Rated Power: 1900W
- Water Pressure: 0.05-0.8 MPa
- Waterproof Rating: IPX4
- Drive System: Belt-driven BLDC
- Thermal Dryer: Not available

## Original Motor

- Manufacturer: KENING
- Model: BLDCA-270-3
- Part Number: 2C109-000040
- Washing Power: 55W
- Spin Power: 270W
- Insulation Class: 155

## Display PCB

- PCB Number: 0320403006A
- PCB Revision: VER F
- Assembly Number: 0321804398D
- TCL Part Number: 3C102-000551
- Version: V23 C890
- Rated Supply: DC 12V

## Main PCB

- Assembly Number: 0321804400B
- TCL Part Number: 3C102-000553
- Rated Input: 220-230V AC

## Potential CN5 Communication Port

Observed PCB markings:

- WI_5V
- NC
- TXD
- RXD
- GND

Port functionality, signal voltage, protocol,
and electrical isolation remain unverified.

## Other Components

- Water Level Sensor: XQB48-07T DC5V
- Water Inlet Valve: FPS180A
- EMI Filter: AERODEV DNF06-T
- Original Door Safety Interlock
- Original Detergent Dispenser
- Suspension and Counterweight Assembly

## Safety Requirements

Do not connect ESP32, Raspberry Pi, or USB logic
analyzers directly to the original PCB.

Professional electrical isolation verification
is required before communication testing.
