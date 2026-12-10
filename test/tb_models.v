`default_nettype none
`timescale 1ns / 1ps
// Bench for the far-end device models in test/models (no chip): only wires for cocotb to
// drive and watch. The "controller" side (what the chip will do later) is bit-banged from
// Python in test_models.py; the models drive their own regs.
module tb_models ();
    reg clk = 0;

    // UART: controller -> device (c2d), device -> controller (d2c)
    reg uart_c2d = 1;
    reg uart_d2c = 1;

    // SPI
    reg spi_sck = 0;
    reg spi_cs_n = 1;
    reg spi_mosi = 0;
    reg spi_miso = 1'bz;

    // I2C: resolved bus nets (written by the I2cBus helper) and every party's pull-low enable
    reg i2c_scl = 1;
    reg i2c_sda = 1;
    reg ctl_scl_low = 0;
    reg ctl_sda_low = 0;
    reg dev_sda_low = 0;
    reg dev_scl_low = 0;

    // Chip-style pads (bit-wise use, like uio_out / uio_oe / ui_in)
    reg [7:0] pad_out = 0;
    reg [7:0] pad_oe = 0;
    reg [7:0] pad_in = 8'hff;
endmodule
