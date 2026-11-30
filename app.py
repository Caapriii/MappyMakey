import streamlit as st

st.title("MappyMakey")

start = st.text_input("Start")
destination = st.text_input("Destination")

if st.button("Plan route"):
    st.write(f"Planning a trip from {start} to {destination}")