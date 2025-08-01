import tkinter as tk
from tkinter import ttk, scrolledtext, filedialog
import serial, serial.tools.list_ports, threading, time, csv, os
from datetime import datetime
import matplotlib.pyplot as plt
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

class PD0Decoder:
    def __init__(self, raw, num_bins=10):
        self.raw = raw
        self.num_bins = num_bins
        self.valid = False
        self.ens_num = 0
        self.velocities = []
        self.echos = []
        self.correlations = []
        self.percent_good = []
        self.heading = 0
        self.pitch = 0
        self.roll = 0
        self.temperature = 0
        self.parse()

    def checksum_valid(self):
        ens_len = int.from_bytes(self.raw[2:4], 'little')
        if len(self.raw) < ens_len + 2:
            return False
        calc = sum(self.raw[:ens_len]) % 65536
        check = int.from_bytes(self.raw[ens_len:ens_len+2], 'little')
        return calc == check

    def parse(self):
        if not self.checksum_valid():
            return
        self.valid = True
        num_types = self.raw[5]
        offsets = [int.from_bytes(self.raw[6+i*2:8+i*2], 'little') for i in range(num_types)]
        for off in offsets:
            dt_id = int.from_bytes(self.raw[off:off+2], 'little')
            if dt_id == 128:
                self.ens_num = int.from_bytes(self.raw[off+2:off+4], 'little')
                self.heading = int.from_bytes(self.raw[off+4:off+6], 'little') * 0.01
                self.pitch = int.from_bytes(self.raw[off+6:off+8], 'little', signed=True) * 0.01
                self.roll = int.from_bytes(self.raw[off+8:off+10], 'little', signed=True) * 0.01
                self.temperature = int.from_bytes(self.raw[off+10:off+12], 'little', signed=True) * 0.01
            elif dt_id == 256:
                self.velocities = [
                    [int.from_bytes(self.raw[off+2+bin*8+beam*2:off+4+bin*8+beam*2],'little',signed=True)*0.001
                     for bin in range(self.num_bins)] for beam in range(4)
                ]
            elif dt_id == 512:
                self.correlations = [
                    [self.raw[off+2+bin*4+beam] for bin in range(self.num_bins)] for beam in range(4)
                ]
            elif dt_id == 768:
                self.echos = [
                    [self.raw[off+2+bin*4+beam] for bin in range(self.num_bins)] for beam in range(4)
                ]
            elif dt_id == 1024:
                self.percent_good = [
                    [self.raw[off+2+bin*4+beam] for bin in range(self.num_bins)] for beam in range(4)
                ]

class SensTermApp:
    def __init__(self, root):
        self.root = root
        self.root.title("SensTerm - ADCP PD0 Terminal")
        self.serial_port = None
        self.running = False
        self.buffer = bytearray()
        self.csv_data = []
        self.start_time = None
        self.plot_type = tk.StringVar(value="Velocity")
        self.decode_type = tk.StringVar(value="Auto")
        self.bin_start = tk.IntVar(value=1)
        self.bin_end = tk.IntVar(value=10)
        self.beam_choice = tk.StringVar(value="All")
        self.pd0_decode = tk.BooleanVar(value=True)
        self.status_text = tk.StringVar(value="Disconnected")
        self.auto_save = tk.BooleanVar(value=False)
        self.save_raw = tk.BooleanVar(value=True)
        self.save_decoded = tk.BooleanVar(value=True)
        self.split_files = tk.BooleanVar(value=False)
        self.save_folder = "./auto_saves"
        os.makedirs(self.save_folder, exist_ok=True)
        self.ensemble_nums = []
        self.plot_values = []
        self.setup_ui()
        self.refresh_ports()

    def setup_ui(self):
        top = ttk.Frame(self.root)
        top.pack(fill='x')
        ttk.Label(top, text="Port:").pack(side='left')
        self.port_var = tk.StringVar()
        self.port_menu = ttk.Combobox(top, textvariable=self.port_var)
        self.port_menu.pack(side='left')
        ttk.Button(top, text="Refresh", command=self.refresh_ports).pack(side='left')
        ttk.Label(top, text="Baud:").pack(side='left')
        self.baud_var = tk.StringVar(value="9600")
        self.baud_menu = ttk.Combobox(top, textvariable=self.baud_var, values=["4800","9600","19200","38400","57600","115200"], state='readonly')
        self.baud_menu.pack(side='left')
        self.connect_btn = ttk.Button(top, text="Connect", command=self.toggle_connection)
        self.connect_btn.pack(side='left')
        ttk.Button(top, text="Send File", command=self.send_file).pack(side='left')
        ttk.Combobox(top, textvariable=self.decode_type, values=["Auto", "HEX", "ASCII", "Binary"], state='readonly').pack(side='left')
        ttk.Combobox(top, textvariable=self.plot_type, values=["Velocity", "Echo", "Correlation", "Percent Good"], state='readonly').pack(side='left')

        ttk.Label(top, text="Bin Start:").pack(side='left')
        ttk.Entry(top, textvariable=self.bin_start, width=3).pack(side='left')
        ttk.Label(top, text="Bin End:").pack(side='left')
        ttk.Entry(top, textvariable=self.bin_end, width=3).pack(side='left')

        ttk.Label(top, text="Beam:").pack(side='left')
        self.beam_menu = ttk.Combobox(top, textvariable=self.beam_choice, values=["All", "0", "1", "2", "3"], state='readonly')
        self.beam_menu.pack(side='left')

        ttk.Checkbutton(top, text="PD0 Decode", variable=self.pd0_decode).pack(side='left')
        ttk.Checkbutton(top, text="Auto Save", variable=self.auto_save).pack(side='left')
        ttk.Checkbutton(top, text="Save Raw", variable=self.save_raw).pack(side='left')
        ttk.Checkbutton(top, text="Save Decoded", variable=self.save_decoded).pack(side='left')
        ttk.Checkbutton(top, text="Split Files", variable=self.split_files).pack(side='left')

        self.timer_lbl = ttk.Label(top, textvariable=self.status_text)
        self.timer_lbl.pack(side='right')

        self.log = scrolledtext.ScrolledText(self.root, height=10)
        self.log.pack(fill='both', expand=True)
        fig, self.ax = plt.subplots()
        self.canvas = FigureCanvasTkAgg(fig, master=self.root)
        self.canvas.get_tk_widget().pack(fill='both', expand=True)

    def refresh_ports(self):
        ports = [p.device for p in serial.tools.list_ports.comports()]
        self.port_menu['values'] = ports
        self.port_var.set(ports[0] if ports else '')

    def toggle_connection(self):
        if self.running:
            self.disconnect()
        else:
            self.connect()

    def connect(self):
        try:
            self.serial_port = serial.Serial(self.port_var.get(), int(self.baud_var.get()), timeout=1)
            self.running = True
            self.start_time = time.time()
            self.connect_btn.config(text="Disconnect")
            self.log_insert(f"[Connected to {self.port_var.get()} at {datetime.now().strftime('%H:%M:%S')}]")
            threading.Thread(target=self.read_serial, daemon=True).start()
            threading.Thread(target=self.update_timer, daemon=True).start()
        except Exception as e:
            self.log_insert(f"[Connection failed: {e}]")

    def disconnect(self):
        self.running = False
        if self.serial_port:
            self.serial_port.close()
        self.connect_btn.config(text="Connect")
        self.status_text.set("Disconnected")
        self.log_insert("[Disconnected]")

    def update_timer(self):
        while self.running:
            elapsed = int(time.time() - self.start_time)
            h, m, s = elapsed // 3600, (elapsed % 3600) // 60, elapsed % 60
            self.status_text.set(f"Connected | {h:02}:{m:02}:{s:02}")
            time.sleep(1)

    def read_serial(self):
        while self.running:
            try:
                if self.serial_port.in_waiting:
                    data = self.serial_port.read(self.serial_port.in_waiting)
                    self.buffer.extend(data)
                    self.process_buffer()
            except Exception as e:
                if self.running:
                    self.log_insert(f"[Read error: {e}]")
                    self.disconnect()

    def process_buffer(self):
        while len(self.buffer) > 2:
            if self.buffer[0] != 0x7f or self.buffer[1] != 0x7f:
                self.buffer.pop(0)
                continue
            ens_len = int.from_bytes(self.buffer[2:4], 'little')
            if len(self.buffer) < ens_len + 2:
                break
            ens = self.buffer[:ens_len+2]
            self.buffer = self.buffer[ens_len+2:]
            decoder = PD0Decoder(ens, num_bins=self.bin_end.get())
            if decoder.valid:
                self.log_insert(f"Ensemble {decoder.ens_num} decoded.")
                self.ensemble_nums.append(decoder.ens_num)
                self.output_decoded_data(decoder)
                self.update_plot()
                if self.auto_save.get():
                    self.auto_save_data(decoder, ens)

    def output_decoded_data(self, d):
        text = f"ensemble_number={d.ens_num},\nheading={d.heading},\npitch={d.pitch},\nroll={d.roll},\ntemperature={d.temperature},\nvelocity={d.velocities},\nbackscatter={d.echos},\npercent_good={d.percent_good},\ncorrelation={d.correlations},\nnum_bins={d.num_bins}\n"
        self.log.insert('end', text + "\n")
        self.log.see('end')

    def auto_save_data(self, d, raw):
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        fname = f"{self.save_folder}/ensemble_{d.ens_num}_{ts}"
        if not self.split_files.get():
            fname = f"{self.save_folder}/log"
        if self.save_raw.get():
            with open(fname + ".bin", "ab") as f:
                f.write(raw)
        if self.save_decoded.get():
            with open(fname + ".csv", "a", newline='') as f:
                writer = csv.writer(f)
                for beam in range(4):
                    for bin in range(d.num_bins):
                        writer.writerow([d.ens_num, beam, bin, d.velocities[beam][bin], d.echos[beam][bin], d.percent_good[beam][bin], d.correlations[beam][bin], d.heading, d.pitch, d.roll, d.temperature])

    def update_plot(self):
        self.ax.clear()
        self.ax.plot(self.ensemble_nums, list(range(len(self.ensemble_nums))))
        self.ax.set_title(self.plot_type.get())
        self.ax.set_xlabel("Ensemble #")
        self.ax.set_ylabel(self.plot_type.get())
        self.canvas.draw()

    def log_insert(self, msg):
        now = datetime.now().strftime("%H:%M:%S")
        self.log.insert('end', f"{now} {msg}\n")
        self.log.see('end')

    def send_file(self):
        filedialog.askopenfilename()

if __name__ == "__main__":
    root = tk.Tk()
    app = SensTermApp(root)
    root.mainloop()
