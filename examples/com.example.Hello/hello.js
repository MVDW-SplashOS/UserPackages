#!/usr/bin/gjs -m
import Adw from 'gi://Adw?version=1';

const app = new Adw.Application({application_id: 'com.example.Hello'});
app.connect('activate', () => new Adw.ApplicationWindow({
    application: app,
    default_width: 360,
    default_height: 360,
    content: new Adw.StatusPage({title: 'Hello', icon_name: 'com.example.Hello'}),
}).present());
app.run([]);
