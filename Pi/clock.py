import time
import tkinter as tk

root = tk.Tk()
root.geometry(f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0")
root.configure(bg="black")
label = tk.Label(root, font=("DejaVu Sans", 56), fg="white", bg="black")
label.pack(expand=True)


def tick():
    label.config(text=time.strftime("%H:%M:%S"))
    root.after(500, tick)


tick()
root.mainloop()