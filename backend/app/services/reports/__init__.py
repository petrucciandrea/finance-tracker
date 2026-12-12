"""
On-demand reports: each module builds one report from the services the screens
already use (never a second implementation of a number) and words its CSV.
Nothing is stored: a report of a closed period reads the same every time because
the amounts underneath are frozen at write time.
"""
